import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import json, os, sys, subprocess, winreg, threading
from pathlib import Path

BASE_DIR  = Path(__file__).parent
CONFIG    = BASE_DIR / "config.json"
SERVER    = BASE_DIR / "server.py"
APP_NAME  = "StreamAway"
REG_KEY   = r"Software\Microsoft\Windows\CurrentVersion\Run"

BG       = "#1a1a2e"
SURFACE  = "#16213e"
ACCENT   = "#e94560"
FG       = "#eaeaea"
FG2      = "#888"
GREEN    = "#4caf50"
BTN_BG   = "#0f3460"

server_proc = None

# ── config helpers ────────────────────────────────────────────────────────────
def load_config():
    if CONFIG.exists():
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    return {"folders": [], "port": 7474, "extensions": [
        ".mp4",".mkv",".avi",".mov",".webm",".m4v",".mpg",".mpeg"
    ]}

def save_config(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

# ── startup registry ──────────────────────────────────────────────────────────
def startup_entry():
    exe = sys.executable          # pythonw.exe when running .pyw
    script = str(Path(__file__).resolve())
    return f'"{exe}" "{script}"'

def get_startup():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
            val, _ = winreg.QueryValueEx(k, APP_NAME)
            return val == startup_entry()
    except FileNotFoundError:
        return False

def set_startup(enabled: bool):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, startup_entry())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass

# ── GUI ───────────────────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.resizable(False, False)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # center window
        w, h = 420, 460
        self.geometry(f"{w}x{h}+{(self.winfo_screenwidth()-w)//2}+{(self.winfo_screenheight()-h)//2}")

        self.cfg = load_config()
        self.auto_start_var  = tk.BooleanVar(value=self.cfg.get("auto_start", False))
        self.start_with_pc   = tk.BooleanVar(value=get_startup())

        self._build()

        if self.auto_start_var.get():
            self.after(300, self.start_server)

    def _build(self):
        pad = dict(padx=18, pady=0)

        # ── header ──
        hdr = tk.Frame(self, bg=SURFACE, height=52)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  ▶  StreamAway", bg=SURFACE, fg=FG,
                 font=("Segoe UI", 14, "bold")).pack(side="left", pady=12)
        self.status_dot = tk.Label(hdr, text="●", bg=SURFACE, fg="#444",
                                   font=("Segoe UI", 18))
        self.status_dot.pack(side="right", padx=16, pady=10)
        self.status_lbl = tk.Label(hdr, text="Stopped", bg=SURFACE, fg=FG2,
                                   font=("Segoe UI", 9))
        self.status_lbl.pack(side="right", pady=14)

        sp = lambda h=8: tk.Frame(self, bg=BG, height=h).pack(fill="x")
        sp(14)

        # ── folders ──
        tk.Label(self, text="Folders", bg=BG, fg=FG2,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", **pad)
        sp(4)

        lf = tk.Frame(self, bg=BG)
        lf.pack(fill="x", padx=18)

        sb = tk.Scrollbar(lf, bg=SURFACE)
        self.folder_list = tk.Listbox(lf, bg=SURFACE, fg=FG, selectbackground=ACCENT,
                                      selectforeground=FG, font=("Segoe UI", 9),
                                      relief="flat", bd=0, height=5,
                                      yscrollcommand=sb.set, activestyle="none")
        sb.config(command=self.folder_list.yview)
        self.folder_list.pack(side="left", fill="x", expand=True, ipady=4, ipadx=6)
        sb.pack(side="left", fill="y")

        for f in self.cfg.get("folders", []):
            self.folder_list.insert(tk.END, f)

        bf = tk.Frame(self, bg=BG)
        bf.pack(fill="x", padx=18, pady=(6, 0))
        self._btn(bf, "+ Add Folder", self.add_folder).pack(side="left")
        self._btn(bf, "− Remove",     self.remove_folder, danger=True).pack(side="left", padx=(8,0))

        sp(14)

        # ── port ──
        pf = tk.Frame(self, bg=BG)
        pf.pack(fill="x", **pad)
        tk.Label(pf, text="Port", bg=BG, fg=FG2,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        self.port_var = tk.StringVar(value=str(self.cfg.get("port", 7474)))
        pe = tk.Entry(pf, textvariable=self.port_var, bg=SURFACE, fg=FG,
                      insertbackground=FG, relief="flat", font=("Segoe UI", 10),
                      width=8)
        pe.pack(side="left", padx=(10,0), ipady=4, ipadx=6)

        sp(18)

        # ── checkboxes ──
        self._check(self, self.start_with_pc,  "Start with Windows",
                    self.toggle_startup).pack(anchor="w", **pad)
        sp(6)
        self._check(self, self.auto_start_var, "Start server automatically",
                    self.save_settings).pack(anchor="w", **pad)

        sp(20)

        # ── divider ──
        tk.Frame(self, bg=SURFACE, height=1).pack(fill="x")
        sp(16)

        # ── action buttons ──
        af = tk.Frame(self, bg=BG)
        af.pack(fill="x", padx=18)
        self._btn(af, "Save Config", self.save_settings,
                  width=14).pack(side="left")
        self.srv_btn = self._btn(af, "▶  Start Server", self.toggle_server,
                                 accent=True, width=16)
        self.srv_btn.pack(side="right")

        sp(16)

        # ── url label ──
        self.url_lbl = tk.Label(self, text="", bg=BG, fg=FG2,
                                font=("Segoe UI", 8), cursor="hand2")
        self.url_lbl.pack()
        self.url_lbl.bind("<Button-1>", self.open_browser)

    # ── widgets ──────────────────────────────────────────────────────────────
    def _btn(self, parent, text, cmd, danger=False, accent=False, width=None):
        kw = dict(width=width) if width else {}
        bg = ACCENT if accent else ("#8b0000" if danger else BTN_BG)
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=FG,
                      relief="flat", font=("Segoe UI", 9), cursor="hand2",
                      activebackground=ACCENT, activeforeground=FG,
                      padx=12, pady=6, bd=0, **kw)
        return b

    def _check(self, parent, var, text, cmd):
        return tk.Checkbutton(parent, variable=var, text=text, command=cmd,
                              bg=BG, fg=FG, selectcolor=SURFACE,
                              activebackground=BG, activeforeground=FG,
                              font=("Segoe UI", 10), cursor="hand2")

    # ── folder actions ────────────────────────────────────────────────────────
    def add_folder(self):
        d = filedialog.askdirectory(title="Choose folder")
        if d:
            self.folder_list.insert(tk.END, d)

    def remove_folder(self):
        sel = self.folder_list.curselection()
        if sel:
            self.folder_list.delete(sel[0])

    # ── startup registry ──────────────────────────────────────────────────────
    def toggle_startup(self):
        try:
            set_startup(self.start_with_pc.get())
        except Exception as e:
            messagebox.showerror("Registry Error", str(e))
            self.start_with_pc.set(not self.start_with_pc.get())

    # ── save config ───────────────────────────────────────────────────────────
    def save_settings(self, show_msg=False):
        self.cfg["folders"]    = list(self.folder_list.get(0, tk.END))
        self.cfg["port"]       = int(self.port_var.get() or 7474)
        self.cfg["auto_start"] = self.auto_start_var.get()
        save_config(self.cfg)
        if show_msg:
            messagebox.showinfo(APP_NAME, "Config saved.")

    # ── server control ────────────────────────────────────────────────────────
    def toggle_server(self):
        global server_proc
        if server_proc and server_proc.poll() is None:
            self.stop_server()
        else:
            self.save_settings()
            self.start_server()

    def start_server(self):
        global server_proc
        if server_proc and server_proc.poll() is None:
            return
        python = sys.executable.replace("pythonw", "python")  # need visible python for subprocess
        server_proc = subprocess.Popen(
            [python, str(SERVER)],
            cwd=str(BASE_DIR),
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        self._set_running(True)
        threading.Thread(target=self._watch_proc, daemon=True).start()

    def stop_server(self):
        global server_proc
        if server_proc:
            server_proc.terminate()
            server_proc = None
        self._set_running(False)

    def _watch_proc(self):
        global server_proc
        if server_proc:
            server_proc.wait()
        self.after(0, lambda: self._set_running(False))

    def _set_running(self, running: bool):
        port = self.cfg.get("port", 7474)
        if running:
            import socket
            ip = socket.gethostbyname(socket.gethostname())
            url = f"http://{ip}:{port}"
            self.status_dot.config(fg=GREEN)
            self.status_lbl.config(text="Running")
            self.srv_btn.config(text="■  Stop Server", bg="#8b0000")
            self.url_lbl.config(text=url, fg=ACCENT)
            self._url = url
        else:
            self.status_dot.config(fg="#444")
            self.status_lbl.config(text="Stopped")
            self.srv_btn.config(text="▶  Start Server", bg=ACCENT)
            self.url_lbl.config(text="")
            self._url = ""

    def open_browser(self, _=None):
        if getattr(self, "_url", ""):
            import webbrowser
            webbrowser.open(self._url)

    # ── close ─────────────────────────────────────────────────────────────────
    def on_close(self):
        if server_proc and server_proc.poll() is None:
            if not messagebox.askyesno(APP_NAME,
                    "Server is running. Stop it and close?"):
                return
            self.stop_server()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
