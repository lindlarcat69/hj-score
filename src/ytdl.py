"""貼網址下載音訊（YouTube / IG / 其他 yt-dlp 支援的網站）
用獨立的 yt-dlp.exe，第一次自動下載、之後每天自動更新（YouTube 常改版，要跟上）"""
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BIN = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HJScore" / "bin"
EXE = BIN / ("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
URL_EXE = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
DENO = BIN / "deno.exe"
URL_DENO = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"


def _fetch(url, dst, log, label, deadline=180):
    """下載檔案：有進度、有時間上限（不會卡住）"""
    req = urllib.request.Request(url, headers={"User-Agent": "HJScore"})
    t0 = time.time()
    tmp = Path(str(dst) + ".part")
    last = 0
    with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if time.time() - t0 > deadline:
                raise TimeoutError(f"超過 {deadline} 秒還沒下載完")
            b = r.read(1 << 18)
            if not b:
                break
            f.write(b)
            done += len(b)
            if time.time() - last > 2:
                last = time.time()
                log(f"    {label} {done / 1e6:.0f} MB" + (f" / {total / 1e6:.0f} MB" if total else ""))
    tmp.replace(dst)
    return dst


def ensure_deno(log=print):
    """YouTube 擋的時候才需要：下載 deno（JavaScript 小工具，約 40MB）"""
    if os.name != "nt":
        return shutil.which("deno")
    if DENO.exists():
        return str(DENO)
    try:
        import zipfile
        log("  YouTube 要多一個小工具（deno，約 40MB），下載中...")
        BIN.mkdir(parents=True, exist_ok=True)
        zp = BIN / "deno.zip"
        _fetch(URL_DENO, zp, log, "deno", deadline=180)
        with zipfile.ZipFile(zp) as z, z.open("deno.exe") as src, open(DENO, "wb") as dst:
            shutil.copyfileobj(src, dst)
        zp.unlink(missing_ok=True)
        return str(DENO)
    except Exception as e:
        log(f"  （deno 下載失敗：{e}）")
        return None


def is_url(s):
    return bool(re.match(r"^https?://", s.strip(), re.I))


def _ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ensure(log=print):
    """準備好 yt-dlp：沒有就下載，超過一天就更新。回傳執行指令（list）"""
    if os.name != "nt":
        return [sys.executable, "-m", "yt_dlp"]
    BIN.mkdir(parents=True, exist_ok=True)
    try:
        if not EXE.exists():
            log("  第一次使用網址功能，下載 yt-dlp...")
            _fetch(URL_EXE, EXE, log, "yt-dlp", deadline=240)
        elif time.time() - EXE.stat().st_mtime > 86400:
            log("  檢查 yt-dlp 更新...")
            subprocess.run([str(EXE), "-U"], capture_output=True, timeout=60, creationflags=NO_WINDOW)
            os.utime(EXE)
        return [str(EXE)]
    except Exception as e:
        log(f"  （yt-dlp 下載/更新失敗：{e}，改用內建版本）")
        return [sys.executable, "-m", "yt_dlp"] if not getattr(sys, "frozen", False) else None


def _run(cmd, url, outdir, log, progress, extra):
    before = set(outdir.glob("*"))
    args = cmd + extra + ["--encoding", "utf-8", "-f", "bestaudio/best", "--no-playlist", "--newline", "--no-mtime",
                          "--restrict-filenames", "--socket-timeout", "30", "-o", str(outdir / "%(title).70s.%(ext)s"),
                          "--print", "before_dl:TITLE=%(title)s", "--print", "after_move:FILE=%(filepath)s", url]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=env)
    title, path, tail = None, None, []
    for line in p.stdout:
        line = line.strip()
        if line:
            tail = (tail + [line])[-10:]
        if line.startswith("TITLE="):
            title = line[6:]
            log(f"  影片：{title}")
        elif line.startswith("FILE="):
            path = line[5:]
        else:
            m = re.search(r"\[download\]\s+([\d.]+)%", line)
            if m and progress:
                progress(float(m.group(1)) / 100)
    p.wait()
    if not path or not os.path.exists(path):
        new = [f for f in outdir.glob("*") if f not in before and f.suffix not in (".part", ".ytdl")]
        if new:
            path = str(max(new, key=lambda f: f.stat().st_mtime))
    ok = bool(path and os.path.exists(path))
    return ok, path, title, "\n".join(tail)


def download(url, outdir, log=print, progress=None):
    """下載音訊，回傳 (檔案路徑, 標題)。先不用 deno 直接抓，YouTube 擋了才補 deno 再試"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = ensure(log)
    if cmd is None:
        return _download_module(url, outdir, log, progress)
    extra = []
    ff = _ffmpeg()
    if ff:
        extra += ["--ffmpeg-location", ff]
    if DENO.exists():
        extra += ["--js-runtimes", f"deno:{DENO}"]
    log("  開始下載...")
    ok, path, title, msg = _run(cmd, url, outdir, log, progress, extra)
    if not ok and re.search(r"youtube\.com|youtu\.be", url, re.I) and not DENO.exists():
        log("  YouTube 擋了一下，補裝小工具再試一次...")
        deno = ensure_deno(log)
        if deno:
            ok, path, title, msg = _run(cmd, url, outdir, log, progress, extra + ["--js-runtimes", f"deno:{deno}"])
    if not ok:
        errs = "\n".join(l for l in msg.splitlines() if not l.startswith("WARNING")) or msg
        if "Sign in" in msg or "login" in msg.lower():
            raise RuntimeError("這個影片要登入才看得到（IG 私人帳號／限制內容），抓不到。可以先自己存成檔案再丟進來。")
        raise RuntimeError("網址下載失敗：\n" + errs)
    return path, title or Path(path).stem


def _download_module(url, outdir, log, progress):
    import yt_dlp

    def hook(d):
        if progress and d.get("status") == "downloading" and d.get("total_bytes"):
            progress(d["downloaded_bytes"] / d["total_bytes"])
    opts = {"format": "bestaudio/best", "noplaylist": True, "outtmpl": str(outdir / "%(title).70s.%(ext)s"),
            "restrictfilenames": True, "quiet": True, "progress_hooks": [hook]}
    ff = _ffmpeg()
    if ff:
        opts["ffmpeg_location"] = ff
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
        path = y.prepare_filename(info)
    return path, info.get("title") or Path(path).stem
