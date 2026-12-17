"""HJ扒譜 新介面：本機小伺服器 + Edge 應用程式視窗（網頁做的介面，比較好看）"""
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

from version import VERSION, APP_NAME

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def res_dir():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


UI = res_dir() / "ui"
DOCS = Path.home() / "Documents" / "HJ扒譜"


class State:
    def __init__(self):
        self.events = []          # 這次工作的所有事件（重新整理頁面可以補回來）
        self.cond = threading.Condition()
        self.running = False
        self.last_ping = time.time()
        self.pinged = False
        self.files = {}
        self.outdir = None
        self.update = None

    def emit(self, kind, data):
        with self.cond:
            self.events.append([kind, data])
            self.cond.notify_all()

    def reset(self):
        with self.cond:
            self.events = []
            self.cond.notify_all()


S = State()


# ------------------------------------------------------------------ 扒譜工作
class LogTap:
    """把套件印出來的東西（tqdm 進度條除外）也送到畫面上的紀錄"""
    def write(self, t):
        if not t or "%|" in t or t.strip() == "":
            return
        for line in t.replace("\r", "\n").splitlines():
            line = line.rstrip()
            if line and "%|" not in line and not line.startswith("Predicting MIDI"):
                S.emit("log", line)

    def flush(self):
        pass


def job(inp, opts):
    old = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = LogTap()
    log = lambda m: S.emit("log", m)
    try:
        title = None
        outdir = None
        if opts.get("uploaded"):
            title = Path(opts["uploaded"]).stem
            outdir = DOCS / f"{title}_譜"
        if "://" in inp:
            import ytdl
            S.emit("stage", {"stage": "download"})
            log("▶ 下載網址的音訊...")
            dl = DOCS / "_下載"
            path, title = ytdl.download(inp, dl, log=log,
                                        progress=lambda p: S.emit("progress", {"stage": "download", "pct": round(p * 100, 1)}))
            import hj_core
            outdir = DOCS / f"{hj_core.safe_name(title)}_譜"
            inp = path
        log("▶ 載入 AI 模組（第一次比較久）...")
        import hj_core
        outdir, files = hj_core.run(
            inp, outdir=str(outdir) if outdir else None, bpm=opts.get("bpm") or None,
            beats=int(opts.get("beats") or 4), start=opts.get("start"), end=opts.get("end"),
            grid=int(opts.get("grid") or 2), separate_on=bool(opts.get("separate", True)),
            pdf=True, log=log, emit=S.emit, title=title)
        S.files, S.outdir = files, outdir
    except Exception as e:
        S.emit("log", traceback.format_exc())
        S.emit("error", {"msg": str(e)})
    finally:
        sys.stdout, sys.stderr = old
        S.running = False


def parse_secs(v):
    if v in (None, ""):
        return None
    v = str(v).strip()
    if ":" in v:
        m, s = v.split(":", 1)
        return int(m) * 60 + float(s)
    return float(v)


def pick_file():
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    p = filedialog.askopenfilename(parent=root, title="選音檔或影片", filetypes=[
        ("音檔/影片", "*.mp3 *.wav *.m4a *.flac *.ogg *.mp4 *.mov *.aac *.webm *.mkv"), ("全部", "*.*")])
    root.destroy()
    return p or ""


# ------------------------------------------------------------------ HTTP
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            b = (UI / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/ping":
            S.last_ping, S.pinged = time.time(), True
            self._json({"ok": True, "running": S.running})
        elif u.path == "/info":
            self._json({"version": VERSION, "running": S.running, "docs": str(DOCS), "update": S.update})
        elif u.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            i = int(parse_qs(u.query).get("from", ["0"])[0])
            try:
                while True:
                    with S.cond:
                        if i > len(S.events):  # 換了新工作
                            i = 0
                        while i >= len(S.events):
                            if not S.cond.wait(timeout=15):
                                break
                        batch = S.events[i:]
                    if not batch:
                        self.wfile.write(b": keep\n\n")
                        self.wfile.flush()
                        continue
                    for k, v in batch:
                        msg = json.dumps({"i": i, "k": k, "v": v}, ensure_ascii=False)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                        i += 1
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return
        else:
            self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/pick":
            self._json({"path": pick_file()})
        elif u.path == "/upload":
            name = Path(unquote(self.headers.get("X-Name", "audio.mp3"))).name
            d = Path(tempfile.mkdtemp(prefix="hjscore_up_"))
            p = d / name
            p.write_bytes(self._body())
            self._json({"path": str(p), "uploaded": str(p)})
        elif u.path == "/start":
            if S.running:
                return self._json({"ok": False, "msg": "還在扒上一首"}, 409)
            d = json.loads(self._body() or b"{}")
            inp = (d.get("input") or "").strip().strip('"')
            if "://" not in inp and not os.path.isfile(inp):
                return self._json({"ok": False, "msg": "找不到這個檔案，或網址格式不對"}, 400)
            try:
                opts = {"bpm": float(d["bpm"]) if d.get("bpm") else None, "beats": d.get("beats", 4),
                        "grid": d.get("grid", 2), "separate": d.get("separate", True),
                        "start": parse_secs(d.get("start")), "end": parse_secs(d.get("end")),
                        "uploaded": d.get("uploaded")}
            except ValueError:
                return self._json({"ok": False, "msg": "BPM / 秒數要填數字"}, 400)
            S.reset()
            S.files, S.outdir, S.running = {}, None, True
            threading.Thread(target=job, args=(inp, opts), daemon=True).start()
            self._json({"ok": True})
        elif u.path == "/open":
            d = json.loads(self._body() or b"{}")
            what = d.get("what")
            target = S.outdir if what == "dir" else S.files.get(what)
            if target and os.path.exists(target):
                os.startfile(target) if os.name == "nt" else subprocess.Popen(["xdg-open", target])
                self._json({"ok": True})
            else:
                self._json({"ok": False}, 404)
        elif u.path == "/update":
            if not S.update:
                return self._json({"ok": False})
            import updater
            threading.Thread(target=updater.download_and_install, args=(S.update["url"],), daemon=True).start()
            self._json({"ok": True})
        else:
            self.send_error(404)


# ------------------------------------------------------------------ 啟動
def find_edge():
    for c in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]:
        if os.path.exists(c):
            return c
    for n in ("msedge", "google-chrome", "chromium", "chrome"):
        w = shutil.which(n)
        if w:
            return w
    return None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def check_update():
    try:
        import updater
        r = updater.check()
        if r:
            S.update = {"version": r[0], "url": r[1], "notes": r[2]}
    except Exception:
        pass


def watchdog():
    """視窗關掉（沒有心跳）就結束程式"""
    start = time.time()
    while True:
        time.sleep(3)
        idle = time.time() - S.last_ping
        if (S.pinged and idle > 20) or (not S.pinged and time.time() - start > 90):
            os._exit(0)


def launch(open_window=True, port=None):
    port = port or free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=check_update, daemon=True).start()
    if open_window:
        threading.Thread(target=watchdog, daemon=True).start()
        edge = find_edge()
        if edge:
            prof = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "HJScore" / "window"
            subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,860",
                              "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                             creationflags=NO_WINDOW)
        else:
            import webbrowser
            webbrowser.open(url)
    srv.serve_forever()
