package org.seaforged.rnode.messenger;

import android.app.Application;
import android.bluetooth.BluetoothDevice;
import android.os.Handler;
import android.os.Looper;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;
import java.io.File;
import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Own one Python interpreter across Activity recreation. The worker owns api and port. */
public final class MessengerHost extends Application {
    interface Listener { void changed(String action); }
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private PyObject api;
    private BlePort port;
    Listener listener;
    JSONObject state;
    boolean busy, stopping, polling, composing;
    String draft = "", recipient = "";
    String error, statusError, stopWarning;
    // A setup or Bluetooth problem and the field or control it names. Kept here to survive rotation.
    String setupIssue, setupKey;
    static final int TCP=0, WIFI=1, BLE=2;
    int mode;
    BluetoothDevice paired;
    String pairedLabel;
    final java.util.Map<String, String> input = new java.util.HashMap<>();

    void start(String host, int port, String name) {
        if (state != null || busy || stopping) return;
        File storage = new File(getNoBackupFilesDir(), "profile");
        invoke("start", storage.getAbsolutePath(), host, port, name);
    }

    void startRadio(String name, Object transport, int freq, int bandwidth, int sf, int cr, int power) {
        if (state != null || busy || stopping || transport == null) return;
        File storage = new File(getNoBackupFilesDir(), "profile");
        invoke("start_radio", storage.getAbsolutePath(), name, transport, freq, bandwidth, sf, cr, power, true);
    }

    void prepare(String name) {
        if (state != null || busy || stopping || mode == TCP) return;
        invoke("prepare", new File(getNoBackupFilesDir(), "profile").getAbsolutePath(), name);
    }

    void poll() { if (state != null && !busy && !stopping && !polling) invoke("status"); }
    void announce() { if (state != null && !busy && !stopping) invoke("announce"); }
    void send(String peer, String text) {
        if (state != null && !busy && !stopping) invoke("send", peer, text);
    }
    void stop() {
        if (stopping || busy) return;
        if (state == null) {
            stopping = true;
            if (listener != null) listener.changed("exit");
            return;
        }
        stopping = true;
        invoke("shutdown");
    }

    private void invoke(String action, Object... args) {
        if (action.equals("status")) polling = true;
        else {
            busy = true;
            error = null;
            if (listener != null) listener.changed("busy");
        }
        worker.execute(() -> {
            JSONObject response = null;
            boolean radio = "start_radio".equals(action), reached = false;
            try {
                if (api == null) {
                    // Reticulum registers Python signal handlers. The thread starting Python
                    // must also run start(), even if an Activity is recreated meanwhile.
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    api = Python.getInstance().getModule("android_runtime").callAttr("engine");
                }
                PyObject module = api;
                if (mode != TCP || "shutdown".equals(action)) {
                    module = Python.getInstance().getModule("radio_runtime");
                    if (radio && args[2] instanceof BluetoothDevice) {
                        port = BlePort.connect(this, (BluetoothDevice) args[2]);
                        args[2] = port;
                    }
                }
                reached = radio;  // From here Python may send radio commands.
                response = new JSONObject(module.callAttr(action, args).toString());
            } catch (IOException e) {
                // Only predefined BlePort errors reach this branch.
                response = new JSONObject(java.util.Collections.singletonMap("error", e.getMessage()));
            } catch (Exception | LinkageError e) {
                // Keep private contents and connection settings out of logcat.
                response = null;
                if (reached) {
                    // Python may already have configured a radio before
                    // conversion of its return value failed on this side.
                    try {
                        Python.getInstance().getModule("radio_runtime").callAttr("shutdown");
                    } catch (Exception | LinkageError ignored) {
                        // Keep the unconfirmed standby warning.
                    }
                }
            } finally {
                if (port != null && ("shutdown".equals(action)
                        || (radio && (response == null || !response.optBoolean("ok"))))) {
                    port.close();
                    port = null;
                }
            }
            final JSONObject value = response;
            final boolean sent = reached;
            main.post(() -> accept(action, value, sent));
        });
    }

    private void accept(String action, JSONObject value, boolean reachedRadio) {
        if (action.equals("status")) polling = false;
        else busy = false;
        String problem = value == null
                ? "The message engine could not complete this action. Close the app and try again."
                : value.optBoolean("ok") ? null : value.optString("error", "The request failed.");
        if (action.equals("status")) statusError = problem;
        else error = problem;
        if (action.equals("shutdown")) {
            // Even a failed history flush is terminal for the RNS singleton.
            // Keep Stop latched and allow the user to acknowledge before exit.
            stopWarning = Ux.stopWarning(mode != TCP && !state.optBoolean("offline"),
                    value != null && value.optBoolean("standby_confirmed"), problem);
            state = null;
        } else if (problem != null) {
            if (action.equals("start_radio")) error = Ux.startFailure(problem, reachedRadio);
        } else {
            if (value.has("address") && value.has("messages")) {
                state = value;
                statusError = null;
            }
            if (action.equals("send")) {
                draft = recipient = "";
                composing = false;
            }
        }
        if (listener != null) listener.changed(action);
    }
}
