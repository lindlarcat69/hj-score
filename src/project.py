"""專案（每首歌一個）：存在輸出資料夾的 project.json；歌曲清單在 %APPDATA%\\HJScore\\library.json"""
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APPDIR = Path(os.environ.get("APPDATA", Path.home())) / "HJScore"
LIB = APPDIR / "library.json"
PROJECT_FILE = "project.json"
AI_FILE = "ai_result.json"


def _read(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)


# ---------------------------------------------------------------- 歌曲清單
def library():
    items = _read(LIB, [])
    out = []
    for it in items:
        if (Path(it["outdir"]) / PROJECT_FILE).exists():
            out.append(it)
    return out


def _lib_put(entry):
    items = [x for x in _read(LIB, []) if x["id"] != entry["id"]]
    items.insert(0, entry)
    _write(LIB, items)


def lib_remove(pid):
    _write(LIB, [x for x in _read(LIB, []) if x["id"] != pid])


def find(pid):
    for it in _read(LIB, []):
        if it["id"] == pid:
            return it
    return None


def load(pid):
    it = find(pid)
    if not it:
        raise KeyError("找不到這首")
    return _read(Path(it["outdir"]) / PROJECT_FILE, None)


def load_ai(pid):
    it = find(pid)
    return _read(Path(it["outdir"]) / AI_FILE, None)


def save(pid, data):
    it = find(pid)
    if not it:
        raise KeyError("找不到這首")
    p = Path(it["outdir"]) / PROJECT_FILE
    if p.exists():
        shutil.copyfile(p, p.with_name("project.備份.json"))
    data["modified"] = time.time()
    _write(p, data)
    it.update(title=data.get("title", it["title"]), modified=data["modified"])
    _lib_put(it)


def create(outdir, data):
    pid = data.get("id") or uuid.uuid4().hex[:12]
    data["id"] = pid
    data.setdefault("created", time.time())
    data["modified"] = time.time()
    outdir = Path(outdir)
    _write(outdir / PROJECT_FILE, data)
    _write(outdir / AI_FILE, {"parts": data["parts"], "grid": data.get("grid"), "chords": data.get("chords", []),
                              "sections": data.get("sections", [])})
    _lib_put({"id": pid, "title": data["title"], "outdir": str(outdir), "created": data["created"],
              "modified": data["modified"], "blank": not data.get("audio")})
    return pid


# ---------------------------------------------------------------- 音檔轉 mp3（播放用，也比較省空間）
def to_mp3(src, dst, ffmpeg):
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src), "-codec:a", "libmp3lame", "-b:a", "192k",
                    str(dst)], check=True, creationflags=NO_WINDOW)
    return dst
