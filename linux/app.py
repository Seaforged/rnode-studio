#!/usr/bin/env python3
"""Desktop front end for the shared RNode Messenger engine. MIT."""

from datetime import datetime
import json
import multiprocessing as mp
import os
from pathlib import Path
import queue
import re
import signal
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import unicodedata

HERE = Path(__file__).resolve().parent
ENGINE = HERE if (HERE / "messenger.py").is_file() else HERE.parent / "messenger"
sys.path.insert(0, str(ENGINE))

BG, INK, MUTED = "#eef4f5", "#122c39", "#496672"
ACCENT, AQUA, PALE = "#07675f", "#57dfca", "#dcf4ee"
EDGE, WHITE, ERROR = "#bdd0d3", "#ffffff", "#9d352c"
UI = "DejaVu Sans"
MONO = "DejaVu Sans Mono"


def worker(channel):
    # Reticulum owns process signal handlers. Start it on this process's main thread.
    os.setsid()
    os.umask(0o077)
    started = False
    try:
        import messenger
        operations = {"start": messenger.start, "send": messenger.send, "status": messenger.status,
                      "announce": messenger.announce, "shutdown": messenger.shutdown}
        while True:
            op, args = json.loads(channel.recv_bytes(65536))
            answer = operations[op](*args)
            if op == "start":
                started = json.loads(answer)["ok"]
            if op == "shutdown":
                started = False
            channel.send_bytes(answer.encode("utf-8"))
            if op == "shutdown" or not started:
                break
    except (EOFError, OSError):
        pass
    finally:
        if started:
            messenger.shutdown()
        channel.close()


class Backend:
    """Keep IPC off Tk's thread and serialize all operations in submission order."""

    def __init__(self):
        context = mp.get_context("spawn")
        self.pipe, child = context.Pipe()
        # RNS stamp generation itself starts child processes on Linux.
        self.proc = context.Process(target=worker, args=(child,), daemon=False)
        self.proc.start()
        child.close()
        self.commands = queue.Queue(maxsize=4)
        self.events = queue.Queue(maxsize=4)
        threading.Thread(target=self.exchange, daemon=True).start()

    def exchange(self):
        try:
            while True:
                op, args = self.commands.get()
                self.pipe.send_bytes(json.dumps([op, args], ensure_ascii=False).encode())
                answer = json.loads(self.pipe.recv_bytes(4 * 1024 * 1024))
                self.events.put((op, answer))
                if op == "shutdown" or (op == "start" and not answer["ok"]):
                    return
        except (OSError, EOFError, ValueError):
            self.events.put(("exit", {"error": "Messaging stopped. Check your profile and restart."}))
        finally:
            self.pipe.close()

    def call(self, op, *args):
        self.commands.put_nowait((op, args))

    def stop(self):
        # Called on application exit after the window has been withdrawn.
        if self.proc.is_alive():
            try:
                self.call("shutdown")
            except queue.Full:
                pass
            self.proc.join(timeout=5)
        # A hung stamp worker can inherit the profile lock. Limit cleanup to
        # our private session and only after graceful shutdown has failed.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if not self.proc.is_alive():
                break
            try:
                if os.getpgid(self.proc.pid) == self.proc.pid:
                    os.killpg(self.proc.pid, sig)
                else:
                    os.kill(self.proc.pid, sig)
            except ProcessLookupError:
                break
            self.proc.join(timeout=1)


def label(parent, text, size=10, fg=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=(UI, size, "bold" if bold else "normal"),
                    bg=parent["bg"], fg=fg, anchor="w", justify="left", **kw)


def button(parent, text, command, *, light=False):
    return tk.Button(parent, text=text, command=command,
                     bg=PALE if light else ACCENT, fg=ACCENT if light else WHITE,
                     activebackground=AQUA, activeforeground=INK, disabledforeground="#719b95",
                     relief="flat", bd=0, font=(UI, 10, "bold"), cursor="hand2",
                     padx=14, pady=9, highlightthickness=2,
                     highlightbackground=parent["bg"], highlightcolor=INK, takefocus=True)


def entry(parent, width, mono=False):
    return tk.Entry(parent, width=width, bg=WHITE, fg=INK, insertbackground=INK,
                    font=(MONO if mono else UI, 11), relief="flat", bd=8,
                    highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT)


def address(text):
    """The LXMF address in typed or pasted text, in lower case, or None. Same rule as the Android client: drop
    whitespace, including no-break and zero-width spaces, accept one <...> pair as RNS prints it, and reject
    everything else instead of repairing it."""
    if not isinstance(text, str) or len(text) > 256:
        return None
    value = "".join(c for c in text if c not in "\t\n\x0b\x0c\r\u200b\ufeff"
                    and unicodedata.category(c) not in ("Zs", "Zl", "Zp"))
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    return value.lower() if re.fullmatch("[0-9a-fA-F]{32}", value) else None


def count(data, key):
    """An optional non-negative integer field of an engine snapshot. Absent or malformed counts as 0."""
    value = data.get(key, 0)
    return value if type(value) is int and value >= 0 else 0


def verification_notice(pending, expired):
    """Banner text for messages the engine holds or discarded unverified. Never names a sender."""
    parts = []
    if pending:
        parts.append(f"{pending} incoming message{'s' if pending != 1 else ''} waiting for sender verification, "
                     "kept in memory only. Ask the person messaging you to choose Announce.")
    if expired:
        parts.append(f"{expired} unverified message{'s' if expired != 1 else ''} discarded this session without "
                     "reaching your inbox. The sender is unknown and may have seen an LXMF acknowledgement; "
                     "ask contacts to announce and send again.")
    return "\n".join(parts)


def first_contact(peer, messages, announced):
    # Anyone who has written to us must already hold our announced identity. Before that, guide the user.
    if not peer or any(not m["outgoing"] and m["peer"] == peer for m in messages):
        return ""
    if not announced:
        return "First contact — choose Announce before sending. Ask them to announce too."
    return "First contact — ask them to announce and confirm they can see your message."


def visible(rows):
    """Incoming rows only once the engine marks them received, so held or unverified data never shows."""
    return [m for m in rows if m["outgoing"] or m["state"] == "received"]


def private_profile():
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local" / "share"
    return data / "rnode-messenger"


class Desktop:
    def __init__(self, root):
        self.root = root
        self.profile = private_profile()
        self.backend = None
        self.address = ""
        self.messages = []
        self.polling = False
        self.pending = None
        self.selected = ""
        self.contacts = []
        self.unread = set()
        self.last_view = None
        self.next_status = 0
        self.announced = False
        self.stamp_wait = None
        root.title("RNode Messenger")
        root.configure(bg=BG)
        root.minsize(760, 540)
        root.geometry(f"{min(root.winfo_screenwidth() - 24, 1024)}x{min(root.winfo_screenheight() - 80, 710)}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        head = tk.Frame(root, bg=INK, padx=22, pady=14)
        head.pack(fill="x")
        mark = tk.Canvas(head, bg=INK, width=36, height=34, highlightthickness=0)
        mark.pack(side="left", padx=(0, 8))
        mark.create_line(5, 21, 17, 10, 29, 21, fill=AQUA, width=2)
        for x, y in [(5, 21), (17, 10), (29, 21)]:
            mark.create_oval(x-4, y-4, x+4, y+4, fill=AQUA, outline="")
        label(head, "RNode Messenger", 14, WHITE, True).pack(side="left")
        self.status = label(head, "Setup", 10, AQUA, True)
        self.status.pack(side="right")
        self.hint = label(root, "", fg=ERROR, wraplength=700)
        self.hint.pack(side="bottom", fill="x", padx=20, pady=8)
        self.setup()
        self.chat()
        self.timer = self.root.after(120, self.respond)

    def setup(self):
        self.landing = tk.Frame(self.root, bg=BG)
        self.landing.pack(fill="both", expand=True)
        card = tk.Frame(self.landing, bg=WHITE, padx=24, pady=18)
        card.place(relx=0.5, rely=0.5, anchor="center")
        label(card, "Connect to Reticulum", 17, bold=True).pack(fill="x")
        label(card, "Direct messaging via LXMF", 10, MUTED).pack(fill="x", pady=(2, 14))
        label(card, "Display name", bold=True).pack(fill="x")
        self.name = entry(card, 48)
        self.name.pack(fill="x", pady=(4, 10))
        row = tk.Frame(card, bg=WHITE)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        label(row, "Reticulum TCP host", bold=True).grid(row=0, column=0, sticky="w")
        label(row, "Port", bold=True).grid(row=0, column=1, sticky="w")
        self.host, self.port = entry(row, 30), entry(row, 8)
        self.host.grid(row=1, column=0, sticky="ew", pady=4, padx=(0, 8))
        self.port.grid(row=1, column=1, pady=4)
        self.port.insert(0, "4242")
        self.custom = tk.BooleanVar()
        tk.Checkbutton(card, text="Use my local Reticulum profile", variable=self.custom,
                       command=self.toggle_mode, font=(UI, 10), bg=WHITE, fg=INK, anchor="w",
                       activebackground=WHITE).pack(fill="x", pady=(7, 2))
        self.explain = label(card, "", 9, MUTED, wraplength=440)
        self.explain.pack(fill="x", pady=(0, 10))
        self.connect = button(card, "Connect", self.start)
        self.connect.pack(fill="x")
        self.name.focus_set()
        self.toggle_mode()

    def toggle_mode(self):
        custom = self.custom.get()
        self.host.configure(state="disabled" if custom else "normal")
        self.port.configure(state="disabled" if custom else "normal")
        if custom:
            self.explain.configure(text=f"Configure your RNode interface in\n{self.profile / 'reticulum/config'}")
        else:
            self.explain.configure(text="Enter a Reticulum server you trust. Your identity and message history stay in this account's profile.")

    def chat(self):
        self.inbox = tk.Frame(self.root, bg=BG, padx=16, pady=10)
        top = tk.Frame(self.inbox, bg=BG)
        top.pack(fill="x", pady=(0, 8))
        label(top, "My LXMF address", 9, MUTED, True).pack(side="left", padx=(0, 7))
        self.my_id = label(top, "")
        self.my_id.configure(font=(MONO, 10))
        self.my_id.pack(side="left")
        button(top, "Copy", self.copy_id, light=True).pack(side="left", padx=7)
        self.share = button(top, "Announce", self.announce, light=True)
        self.share.pack(side="right")
        self.toolbar = top
        # Shown only while the engine reports held or discarded unverified messages.
        self.verify = tk.Label(self.inbox, text="", font=(UI, 10), bg=PALE, fg=INK, anchor="w",
                               justify="left", wraplength=700, padx=10, pady=6)
        left = tk.Frame(self.inbox, bg=WHITE, width=196, padx=12, pady=12)
        left.pack(side="left", fill="y", padx=(0, 12))
        label(left, "Conversations", 11, bold=True).pack(fill="x")
        label(left, "Recent addresses", 9, MUTED).pack(fill="x", pady=(3, 8))
        self.recent = tk.Listbox(left, width=18, height=4, font=(MONO, 10), bg=WHITE, fg=INK,
                                 selectbackground=PALE, selectforeground=ACCENT,
                                 relief="flat", highlightcolor=ACCENT, activestyle="none",
                                 exportselection=False)
        self.recent.pack(fill="both", expand=True)
        self.recent.bind("<<ListboxSelect>>", self.select)
        label(left, "History is stored locally.\nKeep your profile private.", 9, MUTED).pack(pady=(12, 0))
        pane = tk.Frame(self.inbox, bg=WHITE, padx=14, pady=12)
        pane.pack(fill="both", expand=True)
        label(pane, "Recipient LXMF address", 10, bold=True).pack(fill="x")
        self.recipient = entry(pane, 32, mono=True)
        self.recipient.pack(fill="x", pady=(4, 8))
        self.to_address = tk.StringVar(master=pane)
        self.recipient.configure(textvariable=self.to_address)
        self.guide = label(pane, "", 9, MUTED, wraplength=520)
        self.guide.pack(fill="x", pady=(0, 6))
        label(pane, "Ctrl + Enter sends. Enter adds a line.", 9, MUTED).pack(side="bottom", fill="x", pady=(5, 0))
        compose = tk.Frame(pane, bg=WHITE)
        compose.pack(side="bottom", fill="x", pady=(9, 0))
        self.send_button = button(compose, "Send", self.send)
        self.send_button.pack(side="right", padx=(10, 0))
        self.body = tk.Text(compose, font=(UI, 11), height=3, width=12, wrap="word",
                            bg=BG, fg=INK, relief="flat", padx=8, pady=6,
                            highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT)
        self.body.pack(side="left", fill="x", expand=True)
        self.body.bind("<Control-Return>", self.send)
        self.body.bind("<Tab>", lambda _e: self.focus_send())
        scroll = tk.Scrollbar(pane, orient="vertical")
        self.transcript = tk.Text(pane, state="disabled", width=12, height=4, relief="flat",
                                  wrap="word", padx=8, pady=10, fg=INK, font=(UI, 11), bg=BG,
                                  yscrollcommand=scroll.set)
        scroll.configure(command=self.transcript.yview)
        scroll.pack(side="right", fill="y")
        self.transcript.pack(fill="both", expand=True)
        for tag, color in (("me", ACCENT), ("peer", INK)):
            self.transcript.tag_configure(tag, foreground=color, font=(UI, 9, "bold"), spacing1=7)
        self.transcript.tag_configure("text", spacing1=3, spacing3=7)
        self.transcript.tag_configure("empty", foreground=MUTED, spacing1=10)
        # Include mouse selection paste, cutting and changes from assistive tools.
        self.to_address.trace_add("write", lambda *_: self.view())

    def focus_send(self):
        self.send_button.focus_set()
        return "break"

    def note(self, text="", error=False):
        self.hint.configure(text=text, fg=ERROR if error else ACCENT)

    def show_verification(self, text):
        # A separate banner, so status polling never replaces an error or a note in the hint line.
        if text == self.verify["text"]:
            return
        self.verify.configure(text=text)
        if text:
            self.verify.pack(fill="x", pady=(0, 8), after=self.toolbar)
        else:
            self.verify.pack_forget()

    def start(self):
        if self.backend:
            return
        host = self.host.get().strip()
        port = self.port.get().strip()
        if self.custom.get():
            host, port = "", 0
        elif not host or len(host) > 253 or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            self.note("Enter a TCP host and a port from 1 to 65535.", True)
            return
        name = self.name.get().strip()
        if not name or len(name.encode()) > 48:
            self.note("Enter a display name up to 48 UTF-8 bytes.", True)
            return
        try:
            self.backend = Backend()
        except OSError:
            self.note("Could not start the messaging process.", True)
            return
        self.connect.configure(state="disabled")
        self.status.configure(text="Connecting…")
        self.note()
        self.backend.call("start", str(self.profile), host, int(port), name)

    def copy_id(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.address)
        self.note("LXMF address copied.")

    def announce(self):
        if not self.pending and messagebox.askokcancel("Announce identity",
                "Share your LXMF address and display name with the connected Reticulum network?",
                parent=self.root):
            self.submit("announce")

    def submit(self, op, *args):
        self.pending = op
        self.share.configure(state="disabled")
        self.send_button.configure(state="disabled")
        self.note("Sending…" if op == "send" else "Announcing…")
        self.backend.call(op, *args)

    def send(self, event=None):
        if self.pending or not self.backend:
            return "break"
        peer = address(self.recipient.get())
        text = self.body.get("1.0", "end-1c")
        if not peer:
            self.note("Enter a 32-digit hexadecimal LXMF address.", True)
            self.recipient.focus_set()
        elif not text.strip() or len(text.encode()) > 2048:
            self.note("Enter a message up to 2,048 UTF-8 bytes.", True)
            self.body.focus_set()
        else:
            if self.recipient.get() != peer:
                self.to_address.set(peer)  # show exactly the address that is used
            self.body.configure(state="disabled")
            self.recipient.configure(state="disabled")
            self.recent.configure(state="disabled")
            self.submit("send", peer, text)
        return "break"

    def snapshot(self, data):
        status = "Interface online" if data["connected"] else "Waiting for interface"
        stamp = data.get("destination_stamp") if self.announced else None
        if stamp == "pending":
            now = time.monotonic()
            if self.stamp_wait is None:
                self.stamp_wait = now
            minutes, seconds = divmod(int(now - self.stamp_wait), 60)
            status += f"  ·  Local stamp pending {minutes}:{seconds:02d}"
        else:
            self.stamp_wait = None
            if stamp == "ready":
                status += "  ·  Local stamp ready"
        self.status.configure(text=status)
        self.show_verification(verification_notice(count(data, "pending_verification"),
                                                   count(data, "expired_unverified")))
        existing = {m["id"] for m in self.messages}
        self.messages = visible(data["messages"])
        for m in self.messages:
            if not m["outgoing"] and m["id"] not in existing and m["peer"] != self.selected:
                self.unread.add(m["peer"])
        self.view()

    def select(self, event):
        keys = self.recent.curselection()
        if not keys or self.pending == "send":
            return
        peer = self.contacts[keys[0]]
        if peer != address(self.recipient.get()) and self.body.get("1.0", "end-1c").strip():
            self.note("Clear or send the current draft before switching conversations.", True)
            self.view()
            return
        self.to_address.set(peer)
        self.body.focus_set()

    def view(self):
        peer = address(self.to_address.get()) or ""
        guidance = first_contact(peer, self.messages, self.announced)
        if guidance and self.stamp_wait is not None:
            guidance = "First contact — wait for both local stamps. This can take several minutes."
        self.guide.configure(text=guidance)
        if peer not in self.contacts:
            self.recent.selection_clear(0, "end")
        self.unread.discard(peer)
        self.selected = peer
        peers = list(dict.fromkeys(m["peer"] for m in reversed(self.messages)))
        labels = [("• " if p in self.unread else "  ") + p[:7] + "…" + p[-6:] for p in peers]
        if tuple(labels) != self.recent.get(0, "end"):
            self.recent.delete(0, "end")
            for s in labels:
                self.recent.insert("end", s)
        self.contacts = peers
        if peer in peers:
            index = peers.index(peer)
            self.recent.selection_clear(0, "end")
            self.recent.selection_set(index)
        rows = [m for m in self.messages if m["peer"] == peer]
        if self.last_view == (peer, rows):
            return
        bottom = peer != (self.last_view or ("",))[0] or self.transcript.yview()[1] > 0.97
        self.last_view = (peer, rows)
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if not rows:
            self.transcript.insert("end", "Select a conversation or paste an LXMF address.\n"
                                   "Ask the recipient to announce their address first." if not peer
                                   else "No recent messages for this address.", "empty")
        for msg in rows:
            sender = "You" if msg["outgoing"] else "Recipient"
            state = msg["state"]
            if msg["outgoing"] and state == "delivered":
                # The remote LXMF stack can acknowledge before an app filters a message.
                state = "LXMF acknowledged · inbox unconfirmed"
            try:
                stamp = datetime.fromtimestamp(msg["timestamp"]).strftime("%b %d  %H:%M")
            except (OSError, OverflowError, ValueError):
                stamp = "Unknown date"
            self.transcript.insert("end", f"{sender}    {stamp}    {state}\n",
                                   "me" if msg["outgoing"] else "peer")
            self.transcript.insert("end", msg["text"] + "\n", "text")
        self.transcript.configure(state="disabled")
        if bottom:
            self.transcript.see("end")

    def receive(self, op, data):
        if op == "exit":
            self.status.configure(text="Stopped")
            self.show_verification("")  # held messages ended with the engine process
            self.share.configure(state="disabled")
            self.send_button.configure(state="disabled")
            self.note(data["error"], True)
            self.backend.stop()
            self.backend = None
            return
        if op == "start":
            if not data["ok"]:
                self.connect.configure(state="normal")
                self.status.configure(text="Setup")
                self.backend.stop()
                self.backend = None
                self.note(data["error"], True)
                return
            self.address = data["address"]
            self.my_id.configure(text=self.address)
            self.landing.pack_forget()
            self.inbox.pack(fill="both", expand=True)
            self.recipient.focus_set()
            self.note("Use Announce when you want others to discover this address.")
        if op in ("send", "announce"):
            self.pending = None
            self.share.configure(state="normal")
            self.send_button.configure(state="normal")
            if op == "send":
                self.body.configure(state="normal")
                self.recipient.configure(state="normal")
                self.recent.configure(state="normal")
                if data["ok"]:
                    self.body.delete("1.0", "end")
                self.body.focus_set()
            self.note("Check the conversation for LXMF status." if op == "send"
                      else "Announcement requested. Ask the other person to announce too.")
            if op == "announce" and data["ok"]:
                self.announced = True
        if op == "status":
            self.polling = False
        if data["ok"]:
            self.snapshot(data)
        else:
            self.note(data["error"], True)

    def respond(self):
        if self.backend:
            try:
                self.receive(*self.backend.events.get_nowait())
            except queue.Empty:
                pass
            if self.backend and self.address and not self.polling and time.monotonic() >= self.next_status:
                self.polling = True
                self.next_status = time.monotonic() + 1.5
                self.backend.call("status")
        self.timer = self.root.after(120, self.respond)

    def close(self):
        self.root.after_cancel(self.timer)
        self.root.withdraw()
        if self.backend:
            self.backend.stop()
        self.root.destroy()


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        import messenger
        import RNS
        import LXMF
        import serial
        import cryptography
        print("RNS", RNS.__version__, "LXMF", LXMF.__version__, "pySerial", serial.__version__,
              "cryptography", cryptography.__version__, "Tk", tk.TkVersion)
    else:
        window = tk.Tk()
        Desktop(window)
        window.mainloop()
