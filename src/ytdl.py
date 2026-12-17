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


def ensure_deno(log=print):
    """YouTube 現在要 JavaScript 執行環境才抓得穩：第一次自動下載 deno（約 40MB）"""
    if os.name != "nt":
        return shutil.which("deno")
    if DENO.exists():
        return str(DENO)
    try:
        import io, zipfile
        log("  第一次抓 YouTube，下載 deno（YouTube 需要的小工具，約 40MB）...")
        req = urllib.request.Request(URL_DENO, headers={"User-Agent": "HJScore"})
        with urllib.request.urlopen(req, timeout=120) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        BIN.mkdir(parents=True, exist_ok=True)
        with z.open("deno.exe") as src, open(DENO, "wb") as dst:
            shutil.copyfileobj(src, dst)
        return str(DENO)
    except Exception as e:
        log(f"  （deno 下載失敗：{e}，先不用它試試看）")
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
            tmp = EXE.with_suffix(".part")
            req = urllib.request.Request(URL_EXE, headers={"User-Agent": "HJScore"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                f.write(r.read())
            tmp.replace(EXE)
        elif time.time() - EXE.stat().st_mtime > 86400:
            log("  檢查 yt-dlp 更新...")
            subprocess.run([str(EXE), "-U"], capture_output=True, timeout=120, creationflags=NO_WINDOW)
            os.utime(EXE)
        return [str(EXE)]
    except Exception as e:
        log(f"  （yt-dlp 下載/更新失敗：{e}，改用內建版本）")
        return [sys.executable, "-m", "yt_dlp"] if not getattr(sys, "frozen", False) else None


def download(url, outdir, log=print, progress=None):
    """下載音訊，回傳 (檔案路徑, 標題)"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = ensure(log)
    if cmd is None:
        return _download_module(url, outdir, log, progress)
    before = set(outdir.glob("*"))
    args = cmd + ["--encoding", "utf-8", "-f", "bestaudio/best", "--no-playlist", "--newline", "--no-mtime",
                  "--restrict-filenames", "-o", str(outdir / "%(title).70s.%(ext)s"),
                  "--print", "before_dl:TITLE=%(title)s", "--print", "after_move:FILE=%(filepath)s", url]
    ff = _ffmpeg()
    if ff:
        args[len(cmd):len(cmd)] = ["--ffmpeg-location", ff]
    if re.search(r"youtube\.com|youtu\.be", url, re.I):
        deno = ensure_deno(log)
        if deno:
            args[len(cmd):len(cmd)] = ["--js-runtimes", f"deno:{deno}"]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=env)
    title, path, tail = None, None, []
    for line in p.stdout:
        line = line.strip()
        if not line.startswith("WARNING"):
            tail = (tail + [line])[-8:]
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
        # 路徑萬一還是亂碼：直接找資料夾裡新出現的檔案
        new = [f for f in outdir.glob("*") if f not in before and f.suffix not in (".part", ".ytdl")]
        if new:
            path = str(max(new, key=lambda f: f.stat().st_mtime))
    if not path or not os.path.exists(path):
        msg = "\n".join(tail)
        if "Sign in" in msg or "login" in msg.lower():
            raise RuntimeError("這個影片要登入才看得到（IG 私人帳號／限制內容），抓不到。可以先自己存成檔案再丟進來。")
        raise RuntimeError("網址下載失敗：\n" + msg)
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
