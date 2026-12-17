"""自動更新：一天檢查一次 GitHub 最新版本"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from datetime import date
from pathlib import Path

from version import VERSION, REPO

STATE = Path(os.environ.get("APPDATA", Path.home())) / "HJScore" / "state.json"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "HJScore-Setup.exe"


def _ver(v):
    return tuple(int(x) for x in v.lstrip("v").split(".") if x.isdigit())


def _load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(d):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass


def check(force=False):
    """回傳 (新版本號, 下載網址, 更新說明) 或 None"""
    st = _load()
    today = date.today().isoformat()
    if not force and st.get("last_check") == today:
        return None
    st["last_check"] = today
    _save(st)
    req = urllib.request.Request(API, headers={"User-Agent": "HJScore", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        data = json.load(r)
    tag = data.get("tag_name", "")
    if not tag or _ver(tag) <= _ver(VERSION):
        return None
    url = next((a["browser_download_url"] for a in data.get("assets", []) if a["name"] == ASSET), None)
    if not url:
        return None
    return tag.lstrip("v"), url, (data.get("body") or "").strip()


def download_and_install(url, progress=None):
    dst = Path(tempfile.gettempdir()) / ASSET
    req = urllib.request.Request(url, headers={"User-Agent": "HJScore"})
    with urllib.request.urlopen(req, timeout=30) as r, open(dst, "wb") as f:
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
    # 安靜安裝，裝完自動重開
    subprocess.Popen([str(dst), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    os._exit(0)
