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
            main.postDelayed(this, 2000);
        }
    };
    private MessengerHost app;
    private LinearLayout root;
    private TextView error, connection, verify, stamp;
    private Button action, announce;
    private Button select, exit;
    private CheckBox permit;
    private final ArrayList<View> inputs = new ArrayList<>();
    private final java.util.Map<String, EditText> fields = new java.util.HashMap<>();
    private EditText recipient, body;
    private ListView list;
    private InboxAdapter adapter;
    private String rendered;
    private AlertDialog stopWarning;
    private int screen = -1;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        app = (MessengerHost) getApplication();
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
        changed("resume");
        main.post(tick);
    }

    @Override protected void onPause() {
        main.removeCallbacks(tick);
        if (app.listener == this) app.listener = null;
        super.onPause();
    }

    @Override public void onBackPressed() {
        handleBack();
    }

    private void handleBack() {
        if (app.busy || app.stopping) { toast("Wait for the current operation to finish."); return; }
        if (app.composing) showInbox();
        else if (app.state != null && app.state.optBoolean("offline")) app.stop();
        else if (app.state != null) confirmStop();
        else finish();
    }

    @Override public void changed(String event) {
        if (isFinishing()) return;
        if (app.stopping && !app.busy) {
            // RNS cannot be restarted in the same process. Close only our own
            // application process on explicit Stop, after the worker returns.
            if (app.stopWarning != null) {
                if (stopWarning == null) {
                    stopWarning = new AlertDialog.Builder(this)
                            .setTitle("Before closing Messenger")
                            .setMessage(app.stopWarning)
                            .setCancelable(false).setPositiveButton("Close app",(d,w)->exitProcess()).show();
                }
            } else exitProcess();
            return;
        }
        int next = app.state == null ? 0 : app.state.optBoolean("offline") ? 3 : app.composing ? 2 : 1;
        if (next != screen) {
            hideKeyboard();
            screen = next;
            root.removeAllViews();
            inputs.clear();
            fields.clear();
            permit = null;
            exit = select = null;
            error = connection = verify = stamp = null;
            recipient = body = null;
            announce = null;
            if (screen == 0) setup();
            else if (screen == 1) inbox();
            else if (screen == 3) preparation();
            else compose();
        }
        String issue = app.statusError != null ? app.statusError : app.error;
        if (screen == 0 && app.setupIssue != null) issue = issue == null ? app.setupIssue : app.setupIssue + "\n\n" + issue;
        if (issue == null && screen != 3 && app.mode != MessengerHost.TCP && app.state != null
                && !app.state.optBoolean("connected")) {
            issue = "Radio disconnected. Check standby on the board. Stop and reopen to retry.";
        }
        error.setVisibility(issue == null ? View.GONE : View.VISIBLE);
        String issueText = issue == null ? "" : issue;
        if (!TextUtils.equals(error.getText(), issueText)) error.setText(issueText);
        boolean ready = app.statusError == null && app.state != null && app.state.optBoolean("connected");
        if (connection != null) {
            String link = ready ? "Online" : app.statusError != null ? "Unknown"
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
        enable(action, canAct && (screen != 2 || ready));
        if (stamp != null) {
            JSONObject s = app.state;
            String note = Ux.stampStatus(s.optString("stamp"), s.optLong("stamp_seconds"), screen == 3,
                    s.optLong("announce_writes"), s.optLong("tx_bytes"), s.optLong("rx_bytes"),
                    s.optBoolean("awaiting_write"), s.optBoolean("write_unconfirmed"));
            if (!TextUtils.equals(stamp.getText(), note)) stamp.setText(note);
            stamp.setTextColor("failed".equals(s.optString("stamp")) || s.optBoolean("write_unconfirmed") ? ALERT : MUTED);
        }
        if (announce != null) enable(announce, canAct && ready && (app.mode == MessengerHost.TCP ||
                (Ux.stampAvailable(app.state.optString("stamp")) && !app.state.optBoolean("awaiting_write"))));
        if (recipient != null) { recipient.setEnabled(canAct); body.setEnabled(canAct); }
        if (screen == 0) {
            for (View view : inputs) view.setEnabled(canAct);
            if (app.busy) permit.setChecked(false);
            exit.setVisibility(!app.busy && app.error != null ? View.VISIBLE : View.GONE);
            action.setText(app.busy ? "Starting…" : app.mode == MessengerHost.TCP ? "Connect" : "Start radio");
        }
        if (screen == 2) action.setText(app.busy ? "Sending…" : "Send message");
        if (screen == 1) refreshList();
        if (event.equals("announce") && app.error == null) toast("Announce requested");
    }

    private void exitProcess() {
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
        for (String key : fields.keySet()) app.input.put(key, value(key));
        if (permit != null) permit.setChecked(false);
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

    private void setup() {
        SharedPreferences saved = getSharedPreferences("settings", MODE_PRIVATE);
        LinearLayout form = form();
        add(form, text("SEAFORGED    /    LXMF", 12, MINT, true), 8);
        add(form, text("RNode Messenger", 28, INK, true), 8);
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
        LinearLayout tcp = column(), wifi = column(), ble = column(), rf = column();
        for (LinearLayout section : new LinearLayout[]{tcp, wifi, ble, rf}) add(form,section,0);
        setting(tcp,"host","Reticulum server","Hostname or IP address",saved.getString("host",""),false);
        setting(tcp,"port","TCP port","Server listening port",saved.getString("port",""),true)
                .setImeOptions(EditorInfo.IME_ACTION_DONE);
        add(tcp,text("Use a trusted Reticulum TCP interface. Select Wi-Fi instead for a raw RNode KISS socket.",14,MUTED,false),12);
        setting(wifi,"radio","RNode address","Local IPv4 address","",false);
        add(wifi,text("Join the RNode network in Android settings first. Use TCP port 7633 on a trusted network. The local radio control channel is unencrypted.",14,MUTED,false),12);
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
            if (app.busy || app.stopping) return;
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
            app.startRadio(name,app.mode == MessengerHost.BLE ? app.paired : value("radio"),hz,bw,sf,cr,tx);
        });
        add(form, action, 16);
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
        }
    }

    private void picker() {
        if (app.busy || app.mode != MessengerHost.BLE) return;
        if (Build.VERSION.SDK_INT>=31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT},42);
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
            new AlertDialog.Builder(this).setTitle("Paired RNodes")
                    .setItems(names.toArray(new String[0]),(dialog,which)-> {
                        app.paired = devices.get(which);
                        app.pairedLabel = names.get(which);
                        select.setText(app.pairedLabel);
                        permit.setChecked(false);
                        corrected("ble");
                    }).setNegativeButton("Cancel",null).show();
        } catch (SecurityException e) {
            invalid("ble",Ux.NEARBY);
        }
    }

    @Override public void onRequestPermissionsResult(int request,String[] permissions,int[] results) {
        super.onRequestPermissionsResult(request,permissions,results);
        // Empty results mean the request was interrupted, which Android documents as a cancellation, not a refusal.
        if (request != 42 || isFinishing() || select == null || results.length == 0) return;
        if (results[0]==PackageManager.PERMISSION_GRANTED) picker();
        else invalid("ble",Ux.NEARBY);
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
        add(head,address,5);
        if (app.mode != MessengerHost.TCP) {
            add(head,text((app.mode == MessengerHost.BLE ? app.pairedLabel : app.input.get("radio"))
                    + "   ·   " + app.input.get("freq") + " Hz",13,MUTED,false),3);
        }
        LinearLayout actions=row();
        actions.addView(button("Copy ID", false, v -> {
            ClipboardManager clip = getSystemService(ClipboardManager.class);
            clip.setPrimaryClip(ClipData.newPlainText("LXMF delivery address", address.getText()));
            toast("LXMF address copied");
        }),weighted());
        announce=button("Announce", false, v -> new AlertDialog.Builder(this)
                .setTitle("Announce this address?")
                .setMessage("Share your delivery address and display name with reachable Reticulum peers so they can find a path to you.")
                .setNegativeButton("Cancel",null)
                .setPositiveButton("Announce",(dialog,which)->app.announce()).show());
        actions.addView(announce,weighted());
        actions.addView(button("Stop",false,v->confirmStop()),weighted());
        add(head,actions,8);
        addError(head);
        if (app.mode != MessengerHost.TCP) {
            stamp = text("",13,MUTED,false);
            add(head,stamp,6);
        }
        // Below Stop and the error, so engine counts never push either out of the capped header.
        verify = text("",14,MUTED,false);
        verify.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(head,verify,8);
        // Leave the messages and Stop control reachable in landscape and at large font sizes.
        ScrollView header = new ScrollView(this) {
            @Override protected void onMeasure(int w, int h) {
                if (MeasureSpec.getMode(h) == MeasureSpec.AT_MOST) {
                    h = MeasureSpec.makeMeasureSpec(MeasureSpec.getSize(h)*55/100, MeasureSpec.AT_MOST);
                }
                super.onMeasure(w, h);
            }
        };
        header.addView(head);
        root.addView(header,new LinearLayout.LayoutParams(-1,-2));
        list = new ListView(this);
        list.setPadding(dp(12),0,dp(12),0);
        list.setDivider(null);
        list.setDividerHeight(dp(8));
        list.setTranscriptMode(ListView.TRANSCRIPT_MODE_NORMAL);
        list.setStackFromBottom(true);
        list.setOnItemClickListener((parent,v,pos,id) -> showEditor(adapter.getItem(pos).optString("peer")));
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
        action = button("New message", true, v -> showEditor(app.recipient));
        LinearLayout.LayoutParams bottom = new LinearLayout.LayoutParams(-1,-2);
        bottom.setMargins(dp(14),dp(8),dp(14),dp(10));
        root.addView(action,bottom);
    }

    private void confirmStop() {
        if (app.busy) return;
        new AlertDialog.Builder(this).setTitle("Stop messaging?")
                .setMessage("This closes Messenger and its connection. Pending messages may not arrive. Reopen the app to connect again."
                        + (app.mode == MessengerHost.TCP ? "" : " Messenger will request radio standby. Check the board afterward."))
                .setPositiveButton("Stop",(d,w) -> app.stop()).setNegativeButton("Cancel",null).show();
    }

    private void showInbox() {
        if (app.busy) return;
        app.composing=false;
        if (app.draft.isEmpty()) app.recipient="";
        app.error=null;
        changed("view");
    }

    private void showEditor(String peer) {
        if (app.busy) return;
        if (!app.draft.isEmpty() && !peer.equalsIgnoreCase(app.recipient)
                && !peer.equalsIgnoreCase(Ux.address(app.recipient))) {
            new AlertDialog.Builder(this).setTitle("You have an unsent draft")
                    .setMessage("Resume it, or discard it to reply to this contact.")
                    .setPositiveButton("Resume",(d,w) -> showEditor(app.recipient))
                    .setNeutralButton("Discard draft",(d,w) -> {
                        app.draft="";
                        showEditor(peer);
                    })
                    .setNegativeButton("Cancel",null).show();
            return;
        }
        app.recipient=peer;
        app.composing=true;
        app.error=null;
        changed("view");
    }

    private void compose() {
        LinearLayout form = form();
        LinearLayout top=row();
        top.addView(button("‹  Inbox",false,v -> showInbox()),weighted());
        connection=text("",14,MINT,false);
        top.addView(connection);
        form.addView(top);
        add(form,text("New message",24,INK,true),14);
        // Reserve one overflow character so a long paste can never be sent truncated.
        recipient = field(form,"LXMF delivery address","32 hexadecimal characters",257);
        recipient.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        recipient.setTypeface(Typeface.MONOSPACE);
        recipient.setText(app.recipient);
        add(form,text("New contact? Both of you should tap Announce first. Until their app has your announce, it may hide or discard your message.",14,MUTED,false),6);
        body=field(form,"Message","Write to your contact",2049);
        body.setSingleLine(false);
        body.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_CAP_SENTENCES|
                          InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        body.setGravity(Gravity.TOP | Gravity.START);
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
            }
        };
        recipient.addTextChangedListener(change);
        body.addTextChangedListener(change);
        change.afterTextChanged(body.getText());
        addError(form);
        action=button("Send message",true,v -> {
            String peer=Ux.address(app.recipient);
            if (peer == null) {
                recipient.setError("Use a 32-character LXMF delivery address"); return;
            }
            if (app.draft.trim().isEmpty() || app.draft.getBytes(StandardCharsets.UTF_8).length>2048) {
                body.setError("Write a message of up to 2048 bytes"); return;
            }
            hideKeyboard();
            app.send(peer,app.draft);
        });
        add(form,action,14);
        add(form,text("Messages are queued for direct delivery. If the recipient has no known route, ask them to announce and try again.",14,MUTED,false),14);
    }

    private void refreshList() {
        JSONArray rows=app.state.optJSONArray("messages");
        if (rows == null) return;
        String key=rows.toString();
        if (key.equals(rendered)) return;
        adapter.rows=rows;
        adapter.notifyDataSetChanged();
        action.setText(app.draft.isEmpty()?"New message":"Resume draft");
        if (rendered==null && rows.length()>0) list.setSelection(rows.length()-1);
        rendered=key;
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
            card.setPadding(dp(14),dp(11),dp(14),dp(12));
            card.setBackground(shape(out ? SENT : CARD, EDGE));
            String peer=m.optString("peer");
            TextView label=text((out?"To  ":"From  ")+peer,13,out?MINT:MUTED,false);
            label.setTypeface(Typeface.MONOSPACE);
            card.addView(label);
            add(card,text(m.optString("text"),17,INK,false),6);
            String when=DateFormat.format("MMM d, HH:mm", new Date(m.optLong("timestamp")*1000L)).toString();
            String state=m.optString("state");
            add(card,text(when+"   ·   "+Ux.delivery(state),13,
                    state.equals("failed")||state.equals("unconfirmed")?ALERT:MUTED,false),8);
            return card;
        }
    }

    private void notices() {
        try (InputStream stream=getAssets().open("THIRD_PARTY.txt");
             java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream()) {
            byte[] buf=new byte[8192];
            int count;
            while ((count=stream.read(buf))!=-1) out.write(buf,0,count);
            new AlertDialog.Builder(this).setTitle("Open-source notices")
                    .setMessage(out.toString("UTF-8")).setPositiveButton("Close",null).show();
        } catch (IOException e) { toast("Notices unavailable"); }
    }

    private void addError(LinearLayout area) {
        error = text("",15,ALERT,false);
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(area,error,10);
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
        int space=Math.max(dp(20),(getResources().getDisplayMetrics().widthPixels-dp(510))/2);
        v.setPadding(space,dp(18),space,dp(32));
        scroller.addView(v);
        return v;
    }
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
