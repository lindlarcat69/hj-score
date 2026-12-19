"""歌詞：
1. YouTube 有人工字幕 → 直接用（最準）
2. 沒有 → 用 Whisper 聽人聲分軌（第一次會下載語音辨識模型，約 480MB）
3. 再沒有 → YouTube 自動字幕
拿到「每個字在第幾秒」之後，一個字對一個主唱的音。"""
import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np

HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HJScore"
WHISPER_DIR = HOME / "models" / "whisper-small"
WHISPER_REPO = "https://huggingface.co/Systran/faster-whisper-small/resolve/main/"
WHISPER_FILES = ["config.json", "tokenizer.json", "vocabulary.txt", "model.bin"]

CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*(音樂|music|Music|掌聲|applause|笑)[^)]*\)|[♪♫♬~～]")
PUNCT = re.compile(r"^[\s,.!?;:、，。！？；：「」『』（）()\"'“”‘’…\-—·]+$")


def units_from_text(text, t0, t1):
    """一段字（有開始/結束時間）切成一個一個「音節」：中日韓一個字一個，英文一個字一個"""
    text = NOISE.sub(" ", text)
    toks = []
    for m in re.finditer(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]|[A-Za-z0-9'’À-ÿ]+", text):
        toks.append(m.group(0))
    if not toks:
        return []
    span = max(0.05, t1 - t0)
    # 中文字等長分配；英文字照長度分配
    w = np.array([1.0 if CJK.match(t) else 0.6 + 0.25 * len(t) for t in toks])
    edges = t0 + np.concatenate([[0], np.cumsum(w)]) / w.sum() * span
    return [(float(edges[i]), float(edges[i + 1]), toks[i]) for i in range(len(toks))]


# ---------------------------------------------------------------- YouTube 字幕
def parse_json3(path):
    d = json.load(open(path, encoding="utf-8"))
    out = []
    for ev in d.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        st = ev.get("tStartMs", 0) / 1000
        en = st + ev.get("dDurationMs", 0) / 1000
        starts = [st + s.get("tOffsetMs", 0) / 1000 for s in segs]
        for i, s in enumerate(segs):
            txt = s.get("utf8", "")
            if not txt.strip():
                continue
            a = starts[i]
            b = starts[i + 1] if i + 1 < len(starts) else en
            if len(segs) == 1:
                b = en
            out += units_from_text(txt, a, max(b, a + 0.1))
    return out


def parse_vtt(path):
    out = []
    txt = open(path, encoding="utf-8", errors="replace").read()
    for blk in re.split(r"\n\s*\n", txt):
        m = re.search(r"(\d+):(\d+):([\d.]+)\s+-->\s+(\d+):(\d+):([\d.]+)", blk)
        if not m:
            continue
        a = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        b = int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6])
        body = blk[m.end():]
        body = re.sub(r"<[^>]+>", "", body)
        out += units_from_text(body, a, b)
    return out


def _pick(keys, lang, prefer):
    keys = [k for k in keys if k != "live_chat"]
    if not keys:
        return None
    if lang:
        for k in keys:
            if k == lang or k.split("-")[0] == lang.split("-")[0]:
                return k
    for p in prefer:
        for k in keys:
            if k.lower().startswith(p.lower()):
                return k
    return keys[0]


def youtube_subs(url, workdir, log=print):
    """回傳 (units, 來源說明)；抓不到回傳 ([], None)。manual 優先，auto 另外回傳"""
    import ytdl
    cmd = ytdl.ensure(log)
    if not cmd:
        return [], [], None
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    extra = ["--encoding", "utf-8", "--no-playlist", "--socket-timeout", "20"]
    if ytdl.DENO.exists():
        extra += ["--js-runtimes", f"deno:{ytdl.DENO}"]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        r = subprocess.run(cmd + extra + ["-J", "--skip-download", url], capture_output=True, timeout=90,
                           encoding="utf-8", errors="replace", creationflags=ytdl.NO_WINDOW, env=env)
        info = json.loads(r.stdout)
    except Exception as e:
        log(f"  （讀不到影片資訊：{e}）")
        return [], [], None
    lang = info.get("language")
    manual = _pick(list((info.get("subtitles") or {}).keys()), lang,
                   ["zh-TW", "zh-Hant", "zh-HK", "zh", "ja", "ko", "en"])
    autos = list((info.get("automatic_captions") or {}).keys())
    auto = next((k for k in autos if k.endswith("-orig")), None) or (lang if lang in autos else None)

    def grab(code, auto_flag):
        for f in workdir.glob("subs.*"):
            f.unlink()
        args = cmd + extra + ["--skip-download", "--write-auto-subs" if auto_flag else "--write-subs",
                              "--sub-langs", re.escape(code), "--sub-format", "json3/vtt/best",
                              "-o", str(workdir / "subs.%(ext)s"), url]
        try:
            subprocess.run(args, capture_output=True, timeout=90, creationflags=ytdl.NO_WINDOW, env=env)
        except Exception:
            return []
        for f in workdir.glob("subs.*"):
            try:
                if f.suffix == ".json3":
                    return parse_json3(f)
                if f.suffix == ".vtt":
                    return parse_vtt(f)
            except Exception:
                pass
        return []
    man_u = grab(manual, False) if manual else []
    auto_u = grab(auto, True) if auto else []
    return man_u, auto_u, lang


# ---------------------------------------------------------------- Whisper
def whisper_ready():
    return all((WHISPER_DIR / f).exists() for f in WHISPER_FILES)


def ensure_whisper(log=print):
    if whisper_ready():
        return True
    import ytdl
    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
    log("  第一次抓歌詞：下載語音辨識模型（約 480MB，只要下載一次）...")
    try:
        for f in WHISPER_FILES:
            dst = WHISPER_DIR / f
            if not dst.exists():
                ytdl._fetch(WHISPER_REPO + f, dst, log, f"歌詞模型 {f}", deadline=1800)
        return True
    except Exception as e:
        log(f"  （歌詞模型下載失敗：{e}）")
        return False


def whisper_units(wav_path, log=print, model_dir=None):
    """聽人聲分軌，回傳 (units, 語言)"""
    import librosa
    from faster_whisper import WhisperModel
    y, _ = librosa.load(str(wav_path), sr=16000, mono=True)
    peak = np.max(np.abs(y)) + 1e-9
    y = (y / peak * 0.9).astype(np.float32)
    m = WhisperModel(str(model_dir or WHISPER_DIR), device="cpu", compute_type="int8",
                     cpu_threads=max(1, (os.cpu_count() or 2) - 1))
    _, info = m.transcribe(y[: 16000 * 30], beam_size=1, without_timestamps=True)
    lang = info.language
    prompt = {"zh": "以下是繁體中文的歌詞。", "ja": "以下は日本語の歌詞です。"}.get(lang)
    segs, info = m.transcribe(y, language=lang, word_timestamps=True, vad_filter=True,
                              vad_parameters={"min_silence_duration_ms": 700},
                              condition_on_previous_text=False, initial_prompt=prompt,
                              no_speech_threshold=0.5, beam_size=5)
    out = []
    conv = None
    if lang == "zh":
        try:
            import opencc
            conv = opencc.OpenCC("s2twp")
        except Exception:
            conv = None
    for s in segs:
        if s.no_speech_prob > 0.7 or s.avg_logprob < -1.2:
            continue
        for w in (s.words or []):
            if w.probability < 0.25:
                continue
            t = conv.convert(w.word) if conv else w.word
            out += units_from_text(t, w.start, w.end)
    return out, lang


# ---------------------------------------------------------------- 對到音符
def align(units, notes, unit_time):
    """units: [(t0,t1,字)]；notes: 主唱的音 [{id,a,l}]。回傳 {note_id: 字}
    動態規劃：字照順序、一個字一個音，讓「字的時間」跟「音的起音」差最少；對不上的字可以跳過"""
    if not units or not notes:
        return {}
    ns = sorted(notes, key=lambda n: n["a"])
    on = np.array([unit_time(n["a"]) for n in ns])
    N, M = len(units), len(ns)
    SKIP_C, SKIP_N, FAR = 2.5, 0.02, 1.5
    INF = 1e18
    dp = np.full((N + 1, M + 1), INF)
    bk = np.zeros((N + 1, M + 1), np.int8)  # 1=用了音, 2=跳過字, 3=跳過音
    dp[0, :] = np.arange(M + 1) * SKIP_N
    for i in range(1, N + 1):
        t0 = units[i - 1][0]
        cost = np.abs(on - t0)
        cost = np.where(cost > FAR, INF, cost)
        dp[i, 0] = dp[i - 1, 0] + SKIP_C
        bk[i, 0] = 2
        row_prev = dp[i - 1]
        for j in range(1, M + 1):
            best, how = row_prev[j - 1] + cost[j - 1], 1
            v = row_prev[j] + SKIP_C
            if v < best:
                best, how = v, 2
            v = dp[i, j - 1] + SKIP_N
            if v < best:
                best, how = v, 3
            dp[i, j], bk[i, j] = best, how
    res = {}
    i, j = N, int(np.argmin(dp[N]))
    while i > 0 and j >= 0:
        h = bk[i, j]
        if h == 1:
            res[ns[j - 1]["id"]] = units[i - 1][2]
            i, j = i - 1, j - 1
        elif h == 2:
            i -= 1
        else:
            j -= 1
            if j < 0:
                break
    return res


def fill_sequential(text, notes, start_id=None):
    """使用者自己貼歌詞：從某個音開始一個字一個音往後填"""
    toks = [u[2] for u in units_from_text(text, 0, 1)]
    ns = sorted(notes, key=lambda n: n["a"])
    i = 0
    if start_id:
        i = next((k for k, n in enumerate(ns) if n["id"] == start_id), 0)
    res = {}
    for t in toks:
        if i >= len(ns):
            break
        res[ns[i]["id"]] = t
        i += 1
    return res


def get_units(source, vocals_wav, workdir, log=print, progress=None):
    """依序試：YouTube 人工字幕 → Whisper → YouTube 自動字幕。回傳 (units, 說明)"""
    man, auto = [], []
    if source and re.match(r"^https?://", str(source)):
        log("  找 YouTube 字幕...")
        try:
            man, auto, _ = youtube_subs(source, workdir, log)
        except Exception as e:
            log(f"  （字幕失敗：{e}）")
        if len(man) >= 20:
            return man, "YouTube 字幕"
    if vocals_wav and os.path.exists(vocals_wav):
        try:
            if ensure_whisper(log):
                log("  用語音辨識聽歌詞（大概要 1~3 分鐘）...")
                u, lang = whisper_units(vocals_wav, log)
                if len(u) >= 20:
                    return u, f"語音辨識（{lang}）"
                log("  聽不太出歌詞（可能是純演奏）")
        except Exception as e:
            log(f"  （語音辨識失敗：{e}）")
    if len(auto) >= 20:
        return auto, "YouTube 自動字幕"
    return [], None


def unit_time_fn(proj):
    bt = np.asarray(proj.get("beat_times") or [], float)
    g = proj.get("grid") or 2
    if len(bt) < 2:
        spb = 60.0 / (proj.get("bpm") or 90)
        return lambda u: u / g * spb
    x = np.arange(len(bt))
    d1 = bt[-1] - bt[-2]
    return lambda u: float(np.interp(u / g, x, bt)) if u / g <= x[-1] else float(bt[-1] + (u / g - x[-1]) * d1)


def lead_part(proj):
    for i, p in enumerate(proj["parts"]):
        if p.get("id") == "lead":
            return i
    for i, p in enumerate(proj["parts"]):
        if p.get("kind") == "melody":
            return i
    return 0
