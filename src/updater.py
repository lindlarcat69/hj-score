"""自動更新（跟行事曆一樣）：
開程式就檢查、開著每小時再看一次 → 有新版就在背景下載 → 關掉程式時自動安裝（也可以按「現在更新」）"""
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from version import VERSION, REPO

STATE = Path(os.environ.get("APPDATA", Path.home())) / "HJScore" / "state.json"
DL_DIR = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "HJScore" / "update"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "HJScore-Setup.exe"


def _ver(v):
    return tuple(int(x) for x in str(v).lstrip("v").split(".") if x.isdigit())


def _save_state(**kw):
    try:
        st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
        st.update(kw)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st), encoding="utf-8")
    except Exception:
        pass


def check(force=True):
    """回傳 (新版本號, 下載網址, 更新說明) 或 None"""
    req = urllib.request.Request(API, headers={"User-Agent": "HJScore", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    _save_state(last_check=time.strftime("%Y-%m-%d %H:%M"))
    tag = data.get("tag_name", "")
    if not tag or _ver(tag) <= _ver(VERSION):
        return None
    url = next((a["browser_download_url"] for a in data.get("assets", []) if a["name"] == ASSET), None)
    if not url:
        return None
    return tag.lstrip("v"), url, (data.get("body") or "").strip()


def download(url, ver, progress=None):
    """背景下載安裝檔，下載完才改名（避免裝到下載一半的檔）"""
    DL_DIR.mkdir(parents=True, exist_ok=True)
    dst = DL_DIR / f"HJScore-Setup-{ver}.exe"
    if dst.exists():
        return dst
    for old in DL_DIR.glob("HJScore-Setup-*"):
        try:
            old.unlink()
        except Exception:
            pass
    tmp = DL_DIR / f"HJScore-Setup-{ver}.part"
    req = urllib.request.Request(url, headers={"User-Agent": "HJScore"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            done += len(b)
            if progress and total:
                progress(done / total)
    tmp.replace(dst)
    return dst


def install(path, relaunch=True):
    """安靜安裝；relaunch=True 裝完自動重開"""
    subprocess.Popen([str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                      f"/relaunch={1 if relaunch else 0}"])
    os._exit(0)


def download_and_install(url, progress=None):
    """舊版相容"""
    install(download(url, "new", progress), True)
