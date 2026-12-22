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


def contour(pid):
    """主旋律的音高曲線（每秒 50 點，MIDI 音高，小數），算一次就存起來"""
    import json as _j
    import numpy as np
    import librosa
    it = find(pid)
    od = Path(it["outdir"])
    cache = od / "_音高曲線.json"
    if cache.exists():
        return _j.loads(cache.read_text(encoding="utf-8"))
    proj = load(pid)
    au = proj.get("audio") or {}
    src = od / au["mix"]
    if au.get("vocals") and (od / au["vocals"]).exists():
        try:
            yv, _ = librosa.load(str(od / au["vocals"]), sr=8000, mono=True, duration=120)
            ym, _ = librosa.load(str(src), sr=8000, mono=True, duration=120)
            if np.sqrt(np.mean(yv ** 2)) > 0.3 * np.sqrt(np.mean(ym ** 2)):
                src = od / au["vocals"]
        except Exception:
            pass
    sr, hop = 16000, 320
    y, _ = librosa.load(str(src), sr=sr, mono=True)
    from scipy.signal import butter, sosfilt
    y = sosfilt(butter(6, 72, "highpass", fs=sr, output="sos"), y)
    f0, vf, vp = librosa.pyin(y, fmin=70, fmax=1500, sr=sr, frame_length=1024, hop_length=hop)
    e = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop)[0][: len(f0)]
    m = librosa.hz_to_midi(np.nan_to_num(f0, nan=1.0))
    ok = vf & (vp > 0.3) & (e > np.percentile(e, 95) * 0.05)
    vv = m[ok]
    off = 0.0
    if len(vv) > 50:
        off = float(np.angle(np.mean(np.exp(2j * np.pi * (vv - np.round(vv))))) / (2 * np.pi))
    res = {"fps": sr / hop, "off": round(off, 3), "src": src.name,
           "m": [round(float(x), 2) if k else None for x, k in zip(m, ok)]}
    cache.write_text(_j.dumps(res), encoding="utf-8")
    return res
