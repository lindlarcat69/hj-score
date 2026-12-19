"""HJ 扒譜 — 視窗主程式"""
import os
import sys

# 視窗版 exe 沒有主控台，先接好輸出，避免套件印東西時當掉
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import json
import traceback
from pathlib import Path

from version import VERSION, APP_NAME

AUDIO_TYPES = [("音檔/影片", "*.mp3 *.wav *.m4a *.flac *.ogg *.mp4 *.mov *.aac *.webm"), ("全部", "*.*")]


# ------------------------------------------------------------------ 自我測試（打包後在 GitHub 上跑）
def selftest(outdir):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "selftest.log", "w", encoding="utf-8")
    sys.stdout = sys.stderr = logf
    result = {"ok": False}
    try:
        import synth
        import hj_core
        from music21 import converter
        paths, truth = synth.make(str(out / "synth"))
        outdir, files = hj_core.run(str(out / "synth" / "mix.wav"), outdir=str(out / "result"),
                                    log=lambda m: print(m, flush=True), pdf=False,
                                    separate_on=os.environ.get("HJ_NOSEP") != "1")
        import scoring
        proj = json.loads((Path(outdir) / "project.json").read_text(encoding="utf-8"))
        lead = next(p for p in proj["parts"] if p["id"] == "lead")
        g = proj["grid"]
        got = [(n["a"] / g, n["p"][0]) for n in lead["notes"]]
        result = dict(ok=True, files=list(files), meter=proj["beats"], chords=len(proj["chords"]),
                      **scoring.score(got, [(o, m) for o, l, m in truth]))
    except Exception:
        result["error"] = traceback.format_exc()
    (out / "selftest.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    logf.close()
    sys.exit(0 if result.get("ok") and result.get("score", 0) >= 0.6 else 1)


# ------------------------------------------------------------------ 打包後的小測試
def uitest(outdir):
    """測試新介面伺服器能不能開、網址下載工具能不能準備好"""
    import threading, urllib.request
    out = Path(outdir); out.mkdir(parents=True, exist_ok=True)
    res = {}
    try:
        import server
        port = server.free_port()
        threading.Thread(target=server.launch, kwargs={"open_window": False, "port": port}, daemon=True).start()
        import time
        time.sleep(2)
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).read().decode("utf-8")
        info = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/info", timeout=10).read())
        res["ui"] = "開始扒譜" in html
        res["version"] = info["version"]
        import ytdl
        cmd = ytdl.ensure(log=lambda m: None)
        import subprocess as sp
        res["ytdlp"] = sp.run(cmd + ["--version"], capture_output=True, text=True, timeout=60).stdout.strip() if cmd else None
        res["ok"] = bool(res["ui"] and res["ytdlp"])
    except Exception:
        res["ok"] = False
        res["error"] = traceback.format_exc()
    (out / "uitest.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.get("ok") else 1)


def lyricstest(wav, outdir):
    """打包後測試語音辨識（下載模型 → 聽一段英文語音）"""
    out = Path(outdir); out.mkdir(parents=True, exist_ok=True)
    res = {}
    try:
        import lyrics
        res["download"] = lyrics.ensure_whisper(log=lambda m: None)
        u, lang = lyrics.whisper_units(wav)
        res.update(ok=len(u) >= 6, lang=lang, words=[x[2] for x in u])
    except Exception:
        res["ok"] = False
        res["error"] = traceback.format_exc()
    (out / "lyricstest.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.get("ok") else 1)


def gputest(outdir):
    """打包後測試顯卡加速包：真的下載安裝，再用它（CI 沒顯卡，用 CPU 模式）分一首短的"""
    out = Path(outdir); out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "gputest.log", "w", encoding="utf-8")
    res = {}
    try:
        import gpu, synth, hj_core, soundfile as sf
        st = None
        try:
            st = gpu.install(log=lambda m: print(m, file=logf, flush=True))
        except Exception as e:
            if "啟動失敗" not in str(e):
                raise
        res["install"] = st or "installed (no cuda)"
        paths, truth = synth.make(str(out / "gsynth"))
        y, sr = sf.read(paths["mix"] if "mix" in paths else str(out / "gsynth" / "mix.wav"), dtype="float32", always_2d=True)
        mix = y.T[:, : sr * 12]
        if mix.shape[0] == 1:
            mix = mix.repeat(2, 0)
        stems = gpu.separate(mix, str(out / "gsep"), hj_core.MODEL_DIR, log=lambda m: print(m, file=logf, flush=True), device="cpu")
        res["stems"] = sorted(stems)
        res["ok"] = len(stems) == 6 and all(Path(p).exists() for p in stems.values())
    except Exception:
        res["ok"] = False
        res["error"] = traceback.format_exc()
    (out / "gputest.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    logf.close()
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
    elif len(sys.argv) > 3 and sys.argv[1] == "--lyricstest":
        lyricstest(sys.argv[2], sys.argv[3])
    elif len(sys.argv) > 2 and sys.argv[1] == "--gputest":
        gputest(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "--uitest":
        uitest(sys.argv[2])
    else:
        import server
        server.launch()
