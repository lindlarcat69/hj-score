"""顯卡加速包（NVIDIA）
偵測到 NVIDIA 顯卡 → 背景自動下載一套「顯卡版」的分樂器 AI（獨立的小 Python + CUDA 版 PyTorch，約 3GB，只下載一次）
→ 之後分樂器自動用顯卡跑；任何一步失敗都自動退回 CPU，不會壞。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HOME = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "HJScore" / "gpu"
PYDIR = HOME / "python"
PY = PYDIR / "python.exe"
READY = HOME / "ready.json"
PY_VER = "3.12.8"
PY_URL = f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip"
GETPIP = "https://bootstrap.pypa.io/get-pip.py"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"   # RTX 50 系列（Blackwell）要 CUDA 12.8 以上
MIN_DRIVER = 570.0
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _here():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def detect():
    """回傳 {"name":..., "driver":..., "ok":bool, "why":...} 或 None（沒有 NVIDIA 顯卡）"""
    exe = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    if not os.path.exists(exe) and not shutil.which("nvidia-smi"):
        return None
    try:
        r = subprocess.run([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        line = (r.stdout or "").strip().splitlines()[0]
        name, drv, mem = [x.strip() for x in line.split(",")[:3]]
    except Exception:
        return None
    try:
        dv = float(re.match(r"(\d+\.\d+)", drv)[1])
    except Exception:
        dv = 0.0
    info = {"name": name, "driver": drv, "mem_mb": int(float(mem or 0)), "ok": True, "why": ""}
    if dv and dv < MIN_DRIVER:
        info.update(ok=False, why=f"顯卡驅動太舊（{drv}），請到 NVIDIA App 更新驅動到 {MIN_DRIVER:.0f} 以上")
    elif info["mem_mb"] and info["mem_mb"] < 3500:
        info.update(ok=False, why="顯卡記憶體太小（不到 4GB），用 CPU 比較穩")
    return info


OFF = HOME / "off"


def enabled():
    return not OFF.exists()


def set_enabled(on):
    HOME.mkdir(parents=True, exist_ok=True)
    if on:
        OFF.unlink(missing_ok=True)
    else:
        OFF.write_text("1")


def ready():
    try:
        return PY.exists() and json.loads(READY.read_text(encoding="utf-8")).get("cuda") is True
    except Exception:
        return False


def _fetch(url, dst, log, label):
    import ytdl
    ytdl._fetch(url, dst, log, label, deadline=1800)


def _pip(args, log, progress=None, lo=0.0, hi=1.0):
    """跑 pip，讀進度（--progress-bar raw 會印 Progress X of Y）"""
    cmd = [str(PY), "-m", "pip"] + args + ["--progress-bar", "raw", "--no-warn-script-location",
                                           "--disable-pip-version-check"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         env=dict(os.environ, PYTHONUTF8="1", PIP_NO_INPUT="1"))
    tail = []
    for line in p.stdout:
        line = line.strip()
        m = re.match(r"Progress (\d+) of (\d+)", line)
        if m and progress and int(m[2]) > 50_000_000:      # 只看大檔（torch）
            progress(lo + (hi - lo) * int(m[1]) / int(m[2]))
            continue
        if line:
            tail = (tail + [line])[-15:]
            if line.startswith(("Collecting", "Successfully")):
                log("  " + line[:120])
    if p.wait() != 0:
        raise RuntimeError("pip 失敗：\n" + "\n".join(tail))


def install(log=print, progress=None):
    """下載安裝顯卡加速包。progress(0~1)"""
    pr = progress or (lambda f: None)
    HOME.mkdir(parents=True, exist_ok=True)
    if not PY.exists():
        log("  下載小 Python...")
        z = HOME / "python.zip"
        _fetch(PY_URL, z, log, "Python")
        if PYDIR.exists():
            shutil.rmtree(PYDIR, ignore_errors=True)
        with zipfile.ZipFile(z) as f:
            f.extractall(PYDIR)
        z.unlink()
        pth = next(PYDIR.glob("python*._pth"))
        txt = pth.read_text(encoding="utf-8").replace("#import site", "import site")
        pth.write_text(txt + "\nLib\\site-packages\n", encoding="utf-8")
    pr(0.02)
    if not (PYDIR / "Scripts" / "pip.exe").exists() and not (PYDIR / "Lib" / "site-packages" / "pip").exists():
        log("  安裝 pip...")
        gp = HOME / "get-pip.py"
        _fetch(GETPIP, gp, log, "pip")
        r = subprocess.run([str(PY), str(gp), "--no-warn-script-location"], capture_output=True, text=True,
                           creationflags=NO_WINDOW, timeout=600)
        if r.returncode != 0:
            raise RuntimeError("pip 安裝失敗：" + (r.stdout or "")[-400:] + (r.stderr or "")[-400:])
    pr(0.04)
    log("  下載顯卡版 PyTorch（約 3GB，只要一次）...")
    _pip(["install", "torch", "torchaudio", "--index-url", TORCH_INDEX], log, pr, 0.04, 0.92)
    log("  安裝分樂器 AI...")
    _pip(["install", "demucs==4.1.0", "soundfile", "numpy<2.3"], log, pr, 0.92, 0.97)
    pr(0.98)
    r = subprocess.run([str(PY), "-c", "import torch,json;c=torch.cuda.is_available();"
                        "print(json.dumps({'cuda':c,'torch':torch.__version__,'name':torch.cuda.get_device_name(0) if c else ''}))"],
                       capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
    try:
        st = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        raise RuntimeError("裝好了但啟動失敗：" + (r.stderr or "")[-500:])
    st["installed"] = time.strftime("%Y-%m-%d %H:%M")
    READY.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    pr(1.0)
    return st


def separate(mix, workdir, model_dir, log=print, emit=None, device="cuda"):
    """用顯卡包的 Python 跑分樂器。mix: numpy (2, N) 44.1k。回傳 {stem: wav 路徑}；失敗丟例外"""
    import numpy as np
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / "_mix.npy"
    np.save(src, mix.astype(np.float32))
    worker = _here() / "gpu_worker.py"
    cmd = [str(PY), "-u", str(worker), str(src), str(workdir), str(model_dir), device]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
    tail, result = [], None
    for line in p.stdout:
        line = line.strip()
        if line.startswith("PCT "):
            if emit:
                emit("progress", {"stage": "separate", "pct": float(line[4:])})
        elif line.startswith("RESULT "):
            result = json.loads(line[7:])
        elif line.startswith("INFO "):
            log("  " + line[5:])
        elif line:
            tail = (tail + [line])[-20:]
    rc = p.wait()
    try:
        src.unlink()
    except Exception:
        pass
    if rc != 0 or not result:
        raise RuntimeError("顯卡分樂器失敗：\n" + "\n".join(tail))
    return result
