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
LOGF = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "HJScore" / "log.txt"


def flog(msg):
    """寫紀錄檔（出問題時可以拿來查）"""
    try:
        LOGF.parent.mkdir(parents=True, exist_ok=True)
        if LOGF.exists() and LOGF.stat().st_size > 2_000_000:
            LOGF.replace(LOGF.with_name("log.old.txt"))
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + str(msg).rstrip() + "\n")
    except Exception:
        pass
DOCS = Path.home() / "Documents" / "HJ扒譜"


class State:
    def __init__(self):
        self.queue = []           # 排隊的工作 [{jid, input, label, opts, status, project, msg, pct}]
        self.qlock = threading.Lock()
        self.current = None
        self.events = []          # 這次工作的所有事件（重新整理頁面可以補回來）
        self.cond = threading.Condition()
        self.running = False
        self.last_ping = time.time()
        self.pinged = False
        self.files = {}
        self.outdir = None
        self.update = None
        self.gpu = None

    def emit(self, kind, data):
        if kind in ("log", "error", "stage", "job", "jobend", "project"):
            flog(f"[{kind}] {data if kind != 'log' else data}")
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


def job(inp, opts, jobrec=None):
    old = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = LogTap()
    log = lambda m: S.emit("log", m)

    def emit(k, v):
        if jobrec is not None and k == "progress":
            jobrec["pct"] = v.get("pct")
            jobrec["stage"] = v.get("stage")
        if jobrec is not None and k == "stage":
            jobrec["stage"] = v.get("stage")
        S.emit(k, v)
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
                                        progress=lambda p: emit("progress", {"stage": "download", "pct": round(p * 100, 1)}))
            if jobrec is not None:
                jobrec["label"] = title
            import hj_core
            outdir = DOCS / f"{hj_core.safe_name(title)}_譜"
            inp = path
        log("▶ 載入 AI 模組（第一次比較久）...")
        import hj_core
        outdir, files = hj_core.run(
            inp, outdir=str(outdir) if outdir else None, bpm=opts.get("bpm") or None,
            beats=int(opts.get("beats") or 0), start=opts.get("start"), end=opts.get("end"),
            grid=int(opts.get("grid") or 2), separate_on=bool(opts.get("separate", True)),
            pdf=True, log=log, emit=emit, title=title, source=jobrec["input"] if jobrec else inp,
            ensemble=opts.get("ensemble") or "auto")
        S.files, S.outdir = files, outdir
        if jobrec is not None:
            jobrec["status"] = "done"
            jobrec["project"] = next((v["id"] for k, v in S.events if k == "project"), None)
    except Exception as e:
        S.emit("log", traceback.format_exc())
        S.emit("error", {"msg": str(e)})
        if jobrec is not None:
            jobrec["status"] = "error"
            lines = [x.strip() for x in str(e).splitlines() if x.strip()]
            jobrec["msg"] = " ".join(lines[:2])[:200]
    finally:
        sys.stdout, sys.stderr = old


def lyrics_job(pid, rid):
    """譜面上按「自動抓歌詞」：YouTube 字幕 → 語音辨識。結果送回畫面，由畫面套用（避免跟自動存檔打架）"""
    def ev(state, **k):
        S.emit("lyrics", dict(rid=rid, state=state, **k))
    try:
        import project, lyrics
        it = project.find(pid)
        proj = project.load(pid)
        outdir = Path(it["outdir"])
        voc = (proj.get("audio") or {}).get("vocals")
        voc = str(outdir / voc) if voc else None
        units, src = lyrics.get_units(proj.get("source"), voc, outdir / "_字幕", log=lambda m: ev("log", msg=m))
        if not units:
            ev("error", msg="抓不到歌詞（可能是純演奏，或聽不清楚）。可以用「自己貼歌詞」")
            return
        pi = lyrics.lead_part(proj)
        mp = lyrics.align(units, proj["parts"][pi]["notes"], lyrics.unit_time_fn(proj))
        flog(f"[lyrics] {src} units={len(units)} matched={len(mp)}")
        if not mp:
            ev("error", msg="有找到歌詞，但對不上主旋律的音。可以用「自己貼歌詞」")
            return
        ev("done", map=mp, part=pi, src=src, n=len(mp))
    except Exception as e:
        flog("lyrics\n" + traceback.format_exc())
        ev("error", msg=f"抓歌詞失敗：{e}")


def runner():
    """排隊的工作一首一首做"""
    while True:
        try:
            _runner_once()
        except Exception:
            flog("runner\n" + traceback.format_exc())
            S.running = False
            time.sleep(1)


def _runner_once():
    if True:
        jr = None
        with S.qlock:
            for j in S.queue:
                if j["status"] == "waiting":
                    jr = j
                    break
            if jr:
                jr["status"] = "running"
                S.running = True
                S.current = jr["jid"]
        if not jr:
            S.running = False
            time.sleep(0.5)
            return
        S.reset()
        S.emit("job", {"jid": jr["jid"], "label": jr["label"], "input": jr["input"]})
        S.files, S.outdir = {}, None
        job(jr["input"], jr["opts"], jr)
        S.emit("jobend", {"jid": jr["jid"], "status": jr["status"], "project": jr.get("project"), "msg": jr.get("msg")})
        if jr.get("project"):
            # 背景先把音高曲線算好，打開「音高曲線」就不用等
            def _pre(pid=jr["project"]):
                try:
                    import project
                    project.contour(pid)
                except Exception:
                    pass
            threading.Thread(target=_pre, daemon=True).start()
        S.current = None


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
    p = filedialog.askopenfilenames(parent=root, title="選音檔或影片（可以一次選很多首）", filetypes=[
        ("音檔/影片", "*.mp3 *.wav *.m4a *.flac *.ogg *.mp4 *.mov *.aac *.webm *.mkv"), ("全部", "*.*")])
    root.destroy()
    return list(p or [])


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
        try:
            self._get()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            flog("GET " + self.path + "\n" + traceback.format_exc())
            try:
                self._json({"ok": False, "msg": "程式後台出錯（細節在紀錄檔）"}, 500)
            except Exception:
                pass

    def do_POST(self):
        try:
            self._post()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            flog("POST " + self.path + "\n" + traceback.format_exc())
            try:
                self._json({"ok": False, "msg": f"程式後台出錯：{e}"}, 500)
            except Exception:
                pass

    def _get(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            b = (UI / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)
        elif u.path.startswith("/ui/"):
            rel = unquote(u.path[4:])
            f = (UI / rel).resolve()
            if UI.resolve() not in f.parents or not f.is_file():
                return self.send_error(404)
            ctype = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
                     ".json": "application/json", ".html": "text/html"}.get(f.suffix, "application/octet-stream")
            b = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype + "; charset=utf-8" if ctype.startswith("text") else ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/library":
            import project
            with S.qlock:
                q = [dict(j) for j in S.queue if j["status"] in ("waiting", "running", "error")]
            self._json({"items": project.library(), "queue": q})
        elif u.path == "/api/project":
            import project
            pid = parse_qs(u.query).get("id", [""])[0]
            try:
                self._json(project.load(pid))
            except Exception as e:
                self._json({"error": str(e)}, 404)
        elif u.path == "/api/project/ai":
            import project
            pid = parse_qs(u.query).get("id", [""])[0]
            self._json(project.load_ai(pid) or {})
        elif u.path == "/api/contour":
            import project
            pid = parse_qs(u.query).get("id", [""])[0]
            try:
                self._json(project.contour(pid))
            except Exception as e:
                flog("contour\n" + traceback.format_exc())
                self._json({"m": [], "error": str(e)})
        elif u.path == "/api/wave":
            import project
            pid = parse_qs(u.query).get("id", [""])[0]
            try:
                it = project.find(pid)
                od = Path(it["outdir"])
                cache = od / "_波形.json"
                if cache.exists():
                    return self._json(json.loads(cache.read_text(encoding="utf-8")))
                proj = project.load(pid)
                mix = (proj.get("audio") or {}).get("mix")
                import librosa, numpy as np
                y, sr = librosa.load(str(od / mix), sr=4000, mono=True)
                n = 1200
                k = max(1, len(y) // n)
                e = np.abs(y[: k * n]).reshape(-1, k).max(1)
                w = {"env": [round(float(v), 3) for v in e / (e.max() + 1e-9)]}
                cache.write_text(json.dumps(w), encoding="utf-8")
                self._json(w)
            except Exception as e:
                self._json({"env": [], "error": str(e)})
        elif u.path == "/media":
            return self._media(u)
        elif u.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif u.path == "/ping":
            S.last_ping, S.pinged = time.time(), True
            self._json({"ok": True, "running": S.running})
        elif u.path == "/info":
            self._json({"version": VERSION, "running": S.running, "current": S.current, "docs": str(DOCS), "update": S.update, "gpu": S.gpu})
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

    def _export(self):
        d = json.loads(self._body() or b"{}")
        try:
            p = _export_impl(d)
            if d.get("open", True):
                try:
                    os.startfile(p) if os.name == "nt" else None
                except Exception:
                    pass
            self._json({"ok": True, "path": str(p)})
        except Exception as e:
            S.emit("log", traceback.format_exc())
            self._json({"ok": False, "msg": str(e)}, 500)

    def _media(self, u):
        import project
        q = parse_qs(u.query)
        it = project.find(q.get("id", [""])[0])
        if not it:
            return self.send_error(404)
        base = Path(it["outdir"]).resolve()
        f = (base / q.get("f", [""])[0]).resolve()
        if base not in f.parents or not f.is_file():
            return self.send_error(404)
        size = f.stat().st_size
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else max(0, size - int(b))
            end = int(b) if (b and a) else size - 1
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg" if f.suffix == ".mp3" else "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    b = fh.read(min(1 << 16, left))
                    if not b:
                        break
                    self.wfile.write(b)
                    left -= len(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def _post(self):
        u = urlparse(self.path)
        if u.path == "/api/clientlog":
            d = json.loads(self._body() or b"{}")
            flog("[ui] " + str(d.get("msg"))[:2000])
            return self._json({"ok": True})
        if u.path == "/pick":
            ps = pick_file()
            self._json({"paths": ps, "path": ps[0] if ps else ""})
        elif u.path == "/upload":
            name = Path(unquote(self.headers.get("X-Name", "audio.mp3"))).name
            d = Path(tempfile.mkdtemp(prefix="hjscore_up_"))
            p = d / name
            p.write_bytes(self._body())
            self._json({"path": str(p), "uploaded": str(p)})
        elif u.path == "/start":
            d = json.loads(self._body() or b"{}")
            inputs = d.get("inputs") or [d.get("input") or ""]
            inputs = [x.strip().strip('"') for x in inputs if x and x.strip()]
            if not inputs:
                return self._json({"ok": False, "msg": "先貼網址或選檔案"}, 400)
            for x in inputs:
                if "://" not in x and not os.path.isfile(x):
                    return self._json({"ok": False, "msg": f"找不到這個檔案：{x}"}, 400)
            try:
                opts = {"bpm": float(d["bpm"]) if d.get("bpm") else None, "beats": d.get("beats", 0),
                        "grid": d.get("grid", 2), "separate": d.get("separate", True),
                        "start": parse_secs(d.get("start")), "end": parse_secs(d.get("end"))}
            except ValueError:
                return self._json({"ok": False, "msg": "BPM / 秒數要填數字"}, 400)
            ups = d.get("uploaded") or {}
            jids = []
            with S.qlock:
                for x in inputs:
                    o = dict(opts)
                    if x in ups or d.get("uploaded") == x:
                        o["uploaded"] = x
                    label = Path(x).stem if "://" not in x else x
                    jid = f"j{int(time.time() * 1000) % 10**9}{len(S.queue)}"
                    S.queue.append({"jid": jid, "input": x, "label": label, "opts": o, "status": "waiting"})
                    jids.append(jid)
            self._json({"ok": True, "jobs": jids})
        elif u.path == "/api/queue/cancel":
            d = json.loads(self._body() or b"{}")
            with S.qlock:
                S.queue = [j for j in S.queue if not (j["jid"] == d.get("jid") and j["status"] in ("waiting", "error"))]
            self._json({"ok": True})
        elif u.path == "/api/project/save":
            import project
            d = json.loads(self._body() or b"{}")
            try:
                project.save(d["id"], d["project"])
                self._json({"ok": True})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
        elif u.path == "/api/gpu":
            import gpu
            d = json.loads(self._body() or b"{}")
            if d.get("action") in ("on", "off"):
                gpu.set_enabled(d["action"] == "on")
            if d.get("action") in ("on", "retry") and not (S.gpu and S.gpu.get("state") == "installing"):
                threading.Thread(target=gpu_auto, args=(True,), daemon=True).start()
            elif S.gpu:
                S.gpu["enabled"] = gpu.enabled()
                if not gpu.enabled() and S.gpu.get("state") != "installing":
                    S.gpu["state"] = "off"
            self._json({"ok": True, "gpu": S.gpu})
        elif u.path == "/api/lyrics":
            d = json.loads(self._body() or b"{}")
            threading.Thread(target=lyrics_job, args=(d.get("id"), d.get("rid")), daemon=True).start()
            self._json({"ok": True})
        elif u.path == "/api/project/remove":
            import project
            d = json.loads(self._body() or b"{}")
            project.lib_remove(d.get("id"))
            self._json({"ok": True})
        elif u.path == "/api/blank":
            import project, uuid as _uuid
            d = json.loads(self._body() or b"{}")
            title = (d.get("title") or "未命名").strip()
            safe = "".join("_" if c in '\\/:*?"<>|' else c for c in title)[:60] or "未命名"
            outdir = DOCS / f"{safe}_譜"
            if outdir.exists():
                outdir = DOCS / f"{safe}_譜_{time.strftime('%m%d%H%M%S')}"
            g = 4
            parts = [{"id": f"p{i}", "name": p.get("name") or f"聲部{i+1}", "kind": p.get("kind", "melody"),
                      "inst": p.get("inst", "c"), "notes": []} for i, p in enumerate(d.get("parts") or [{"name": "旋律"}])]
            data = {"title": title, "grid": g, "beats": int(d.get("beats") or 4), "key": int(d.get("key") or 0),
                    "mode": d.get("mode") or "major", "bpm": float(d.get("bpm") or 90), "transpose": 0,
                    "minUnits": int(d.get("bars") or 16) * int(d.get("beats") or 4) * g,
                    "parts": parts, "chords": [], "sections": [], "audio": {}, "beat_times": []}
            pid = project.create(outdir, data)
            self._json({"ok": True, "id": pid})
        elif u.path == "/api/export":
            return self._export()
        elif u.path == "/open":
            d = json.loads(self._body() or b"{}")
            what = d.get("what")
            target = S.outdir if what == "dir" else S.files.get(what)
            if d.get("project"):
                import project
                it = project.find(d["project"])
                base = Path(it["outdir"]) if it else None
                target = str(base / d.get("path", "")) if base else None
                if target and base.resolve() not in Path(target).resolve().parents and Path(target).resolve() != base.resolve():
                    target = None
            if target and os.path.exists(target):
                os.startfile(target) if os.name == "nt" else subprocess.Popen(["xdg-open", target])
                self._json({"ok": True})
            else:
                self._json({"ok": False}, 404)
        elif u.path == "/update":
            u = S.update
            if not u or not u.get("ready"):
                return self._json({"ok": False, "msg": "新版還在下載"})
            self._json({"ok": True})
            import updater
            threading.Timer(0.5, updater.install, args=(u["path"], True)).start()
        else:
            self.send_error(404)


def _export_impl(d):
    import project, base64
    it = project.find(d["id"])
    if not it:
        raise KeyError("找不到這首")
    out = Path(it["outdir"]) / "匯出"
    out.mkdir(parents=True, exist_ok=True)
    name = "".join("_" if c in '\\/:*?"<>|' else c for c in d.get("name") or "樂譜")[:80]
    kind = d["kind"]
    if kind == "pdf":
        css = ("@page{size:A4;margin:0}body{margin:0}.pg{width:210mm;height:296mm;overflow:hidden;break-after:page}"
               ".pg:last-child{break-after:auto}.pg svg{width:210mm;height:296mm}")
        html = ("<!DOCTYPE html><html><head><meta charset='utf-8'><style>" + css + "</style></head><body>"
                + "".join(f"<div class='pg'>{svg}</div>" for svg in d["svgs"]) + "</body></html>")
        hp = out / f"{name}.html"
        hp.write_text(html, encoding="utf-8")
        import hj_core
        pdf = out / f"{name}.pdf"
        ok = hj_core.html_to_pdf(hp, pdf)
        hp.unlink(missing_ok=True)
        if not ok:
            raise RuntimeError("PDF 轉檔失敗（找不到 Edge）")
        return pdf
    if kind == "midi":
        p = out / f"{name}.mid"
        p.write_bytes(base64.b64decode(d["data"]))
        return p
    if kind == "mei":
        p = out / f"{name}.mei"
        p.write_text(d["data"], encoding="utf-8")
        return p
    if kind == "musicxml":
        import hj_core
        p = out / f"{name}.musicxml"
        hj_core.export_musicxml(project.load(d["id"]), d.get("parts"), d.get("transpose", 0), p)
        return p
    raise ValueError("不支援的格式")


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
    """開程式就檢查，之後每小時一次；有新版就背景下載，下載好等關程式時自動裝"""
    import updater
    time.sleep(4)
    while True:
        try:
            r = updater.check()
            if r and not (S.update and S.update.get("ready") and S.update["version"] == r[0]):
                ver, url, notes = r
                S.update = {"version": ver, "notes": notes, "ready": False, "pct": 0}
                flog(f"有新版 v{ver}，背景下載中")
                path = updater.download(url, ver, progress=lambda p: S.update.__setitem__("pct", round(p * 100)))
                S.update.update(ready=True, path=str(path), pct=100)
                flog(f"新版 v{ver} 下載好了：{path}")
        except Exception as e:
            flog(f"檢查更新失敗：{e}")
        time.sleep(3600)


def gpu_auto(force=False):
    """偵測 NVIDIA 顯卡；有的話背景自動裝顯卡加速包"""
    import gpu
    if not force:
        time.sleep(6)
    info = gpu.detect()
    if not info:
        S.gpu = None
        return
    S.gpu = {"name": info["name"], "state": "checking", "pct": 0, "enabled": gpu.enabled()}
    if gpu.ready():
        S.gpu["state"] = "ready"
        return
    if not info["ok"]:
        S.gpu.update(state="unsupported", msg=info["why"])
        return
    if not gpu.enabled():
        S.gpu["state"] = "off"
        return
    S.gpu["state"] = "installing"
    flog(f"偵測到 {info['name']}（驅動 {info['driver']}），背景安裝顯卡加速包")
    try:
        gpu.install(log=flog, progress=lambda f: S.gpu.__setitem__("pct", round(f * 100)))
        S.gpu.update(state="ready", pct=100)
        flog("顯卡加速包裝好了")
    except Exception as e:
        flog("顯卡加速包安裝失敗\n" + traceback.format_exc())
        S.gpu.update(state="error", msg=str(e)[-300:])


def window_alive():
    """Edge 的 HJ扒譜 視窗還在不在（視窗縮小時心跳可能變慢，不能只看心跳）"""
    if os.name != "nt":
        return False
    try:
        cmd = ("(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
               "Where-Object { $_.CommandLine -like '*HJScore\\window*' } | Measure-Object).Count")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                           capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        return int((r.stdout or "0").strip() or 0) > 0
    except Exception as e:
        flog(f"檢查視窗失敗：{e}")
        return False


def watchdog():
    """視窗關掉（沒有心跳、Edge 視窗也不在了）就結束程式"""
    start = time.time()
    while True:
        time.sleep(3)
        idle = time.time() - S.last_ping
        if (S.pinged and idle > 40) or (not S.pinged and time.time() - start > 90):
            if S.running:          # 還在扒譜就等它做完
                continue
            if S.gpu and S.gpu.get("state") == "installing":   # 顯卡加速包裝完再關
                continue
            if window_alive():     # 視窗其實還開著（只是縮小/被蓋住）
                S.last_ping = time.time()
                continue
            u = S.update
            if u and u.get("ready") and u.get("path"):
                flog(f"關閉程式，自動安裝新版 v{u['version']}")
                import updater
                updater.install(u["path"], relaunch=False)
            os._exit(0)


def launch(open_window=True, port=None):
    port = port or free_port()
    flog(f"===== HJ扒譜 v{VERSION} 啟動 port={port} frozen={getattr(sys, 'frozen', False)}")
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=check_update, daemon=True).start()
    threading.Thread(target=gpu_auto, daemon=True).start()
    threading.Thread(target=runner, daemon=True).start()
    if open_window:
        threading.Thread(target=watchdog, daemon=True).start()
        edge = find_edge()
        if edge:
            prof = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "HJScore" / "window"
            subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,860",
                              "--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
                              # 視窗縮小或被蓋住時不要把心跳放慢（不然程式會以為視窗關了）
                              "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                              "--disable-backgrounding-occluded-windows"],
                             creationflags=NO_WINDOW)
        else:
            import webbrowser
            webbrowser.open(url)
    srv.serve_forever()
