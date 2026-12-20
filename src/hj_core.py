"""
HJ 扒譜 核心
音檔 -> AI 分樂器(demucs) -> 每軌 AI 轉音符(basic-pitch) -> 總譜 + 分譜 (MusicXML / MIDI / HTML / PDF)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
import librosa
from music21 import (stream, note, chord, meter, tempo as m21tempo, key as m21key,
                     clef, metadata, instrument, layout)

import logging
logging.getLogger().setLevel(logging.ERROR)

SR_TRANS = 22050
NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


MODEL_DIR = base_dir() / "models"

# ---------------------------------------------------------------- 樂器設定
# kind: melody 單音 / poly 多音 / piano 大譜表 / bass 低音單音
# written: 記譜比實際高幾個半音（移調樂器）
PART_DEFS = {
    "lead":   dict(name="獨奏 B♭ Trumpet", short="Tpt.", kind="melody", written=2,  clef="treble"),
    "other":  dict(name="管樂組", short="Horns", kind="poly", written=0, clef="auto"),
    "guitar": dict(name="吉他", short="Gtr.", kind="poly", written=12, clef="treble"),
    "piano":  dict(name="鋼琴", short="Pno.", kind="piano", written=0, clef="grand"),
    "bass":   dict(name="貝斯", short="Bass", kind="bass", written=12, clef="bass"),
}
ORDER = ["lead", "other", "guitar", "piano", "bass"]


def log_default(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- 讀檔
def load_mix(path, start=None, end=None, sr=44100):
    dur = (end - (start or 0)) if end else None
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".wav", ".mp3", ".flac", ".ogg", ".aiff", ".aif"):
        import imageio_ffmpeg
        tmp = os.path.join(tempfile.mkdtemp(prefix="hjscore_"), "in.wav")
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-i", path, "-vn",
                        "-ac", "2", "-ar", str(sr), tmp], check=True, creationflags=NO_WINDOW)
        path = tmp
    y, _ = librosa.load(path, sr=sr, mono=False, offset=start or 0.0, duration=dur)
    if y.ndim == 1:
        y = np.stack([y, y])
    return y.astype(np.float32)


# ---------------------------------------------------------------- 分樂器
def _noop(*a, **k):
    pass


def separate(mix, workdir, log=log_default, emit=_noop):
    """有顯卡加速包就用顯卡，失敗自動退回 CPU"""
    try:
        import gpu
        if os.environ.get("HJ_NOGPU") != "1" and gpu.enabled() and gpu.ready():
            import time as _t
            log("▶ 分樂器中（用顯卡，通常 1~2 分鐘）...")
            t0 = _t.time()
            paths = gpu.separate(mix, workdir, MODEL_DIR, log=log, emit=emit)
            log(f"  顯卡分好了（{_t.time() - t0:.0f} 秒）")
            return paths
    except Exception as e:
        log(f"  （顯卡分樂器失敗，改用 CPU：{str(e)[-300:]}）")
    return separate_cpu(mix, workdir, log, emit)


def separate_cpu(mix, workdir, log=log_default, emit=_noop):
    import torch
    from demucs.pretrained import get_model
    from demucs.apply import apply_model

    log("▶ 載入分樂器 AI...")
    if (MODEL_DIR / "htdemucs_6s.yaml").exists():
        model = get_model("htdemucs_6s", repo=MODEL_DIR)
    else:
        model = get_model("htdemucs_6s")
    model.eval()
    wav = torch.from_numpy(mix)
    ref = wav.mean(0)
    mu, sd = ref.mean(), ref.std() + 1e-8
    wav = (wav - mu) / sd
    threads = max(1, (os.cpu_count() or 2) - 1)
    torch.set_num_threads(threads)
    mins = mix.shape[1] / 44100 / 60
    log(f"▶ 分樂器中（{mins:.1f} 分鐘的音檔，CPU 大約要 {max(1, round(mins * 1.5))}~{max(2, round(mins * 4))} 分鐘）...")
    torch.manual_seed(0)
    total = mix.shape[1]
    nbag = len(getattr(model, "models", [model]))

    def cb(d):
        if d.get("state") == "end":
            frac = (d.get("model_idx_in_bag", 0) + min(1.0, (d.get("segment_offset", 0) + 44100 * 8) / total)) / nbag
            emit("progress", {"stage": "separate", "pct": round(min(frac, 1.0) * 100, 1)})
    with torch.no_grad():
        out = apply_model(model, wav[None], device="cpu", shifts=1, split=True, overlap=0.25,
                          progress=True, callback=cb)[0]
    out = out * sd + mu
    os.makedirs(workdir, exist_ok=True)
    paths = {}
    zh = {"vocals": "主旋律", "drums": "鼓", "bass": "貝斯", "guitar": "吉他", "piano": "鋼琴", "other": "管樂其他"}
    for name, src in zip(model.sources, out):
        p = os.path.join(workdir, f"{zh.get(name, name)}.wav")
        sf.write(p, src.numpy().T, 44100)
        paths[name] = p
    log("  分好了：" + "、".join(zh.get(s, s) for s in model.sources))
    return paths


# ---------------------------------------------------------------- 轉音符
_BP = None


def transcribe(wav_path, onset=0.5, frame=0.3, min_ms=90, fmin=None, fmax=None):
    global _BP
    from basic_pitch.inference import predict, Model
    from basic_pitch import build_icassp_2022_model_path, FilenameSuffix
    if _BP is None:
        _BP = Model(build_icassp_2022_model_path(FilenameSuffix.onnx))
    _, _, events = predict(wav_path, _BP, onset_threshold=onset, frame_threshold=frame,
                           minimum_note_length=min_ms, minimum_frequency=fmin,
                           maximum_frequency=fmax, melodia_trick=True)
    return [(float(s), float(e), int(p), float(a)) for s, e, p, a, *_ in events]


def rms(path):
    y, _ = sf.read(path, dtype="float32")
    if y.ndim > 1:
        y = y.mean(1)
    return float(np.sqrt(np.mean(y ** 2)) + 1e-12)


def melody_pyin(wav_path, low="E3", high="C7", mono=False):
    """主旋律追蹤：抓最突出的那條單音線（獨奏通常最大聲、最前面）
    mono=True：只有一個人在唱/哼/吹 → 音高有點飄也不要一直切成碎音（遲滯），濾掉電源嗡嗡聲"""
    from scipy.signal import butter, sosfilt
    hop = 256
    y, sr = librosa.load(wav_path, sr=SR_TRANS, mono=True)
    fmin = librosa.note_to_hz(low)
    hp = max(fmin * 0.9, 72.0) if mono else fmin * 0.9
    y = sosfilt(butter(6 if mono else 4, hp, "highpass", fs=sr, output="sos"), y)
    f0, voiced, prob = librosa.pyin(y, fmin=fmin, fmax=librosa.note_to_hz(high), sr=sr,
                                    hop_length=hop, frame_length=2048)
    n = len(f0)
    midi = np.where(voiced, librosa.hz_to_midi(np.nan_to_num(f0, nan=1.0)), np.nan)
    e = librosa.feature.rms(y=y, hop_length=hop)[0][:n]
    midi[e < (np.percentile(e, 95) * 0.1 if mono else np.max(e) * 0.03)] = np.nan
    # 整首偏高/偏低一點點（樂器沒調準、錄音速度）→ 先校正，免得剛好卡在兩個音中間
    vv = midi[~np.isnan(midi)]
    if len(vv) > 50:
        off = float(np.angle(np.mean(np.exp(2j * np.pi * (vv - np.round(vv))))) / (2 * np.pi))
        if 0.08 < abs(off) < 0.45:
            midi = midi - off
    r = np.round(midi)
    sm = r.copy()
    for i in range(n):
        w = r[max(0, i - 2): i + 3]
        w = w[~np.isnan(w)]
        sm[i] = np.median(w) if len(w) >= 3 and not np.isnan(r[i]) else r[i]
    if mono:
        # 遲滯：音高要「離開目前的音超過 0.7 個半音、而且維持一小段」才算換音
        c = midi.copy()
        for i in range(n):
            w = midi[max(0, i - 3): i + 4]
            w = w[~np.isnan(w)]
            c[i] = np.median(w) if len(w) >= 3 and not np.isnan(midi[i]) else midi[i]
        sm = np.full(n, np.nan)
        cur, cand, cnt = None, None, 0
        for i in range(n):
            v = c[i]
            if np.isnan(v):
                cur, cand, cnt = None, None, 0
                continue
            if cur is None:
                cur = round(v)
            elif abs(v - cur) > 0.7:
                q = round(v)
                cnt = cnt + 1 if q == cand else 1
                cand = q
                if cnt >= 5:
                    cur = cand
                    sm[i - cnt + 1:i] = cur
                    cnt = 0
            else:
                cnt = 0
            sm[i] = cur
        r = np.where(np.isnan(sm), np.nan, np.round(midi))
    # 主旋律有多「突出」：這個音的泛音能量 / 全部能量。獨奏在吹時很高；伴奏和弦、雜音很低
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop))[:, :n]
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    band = (freqs > 80) & (freqs < 5000)
    tot = S[band].sum(0) + 1e-9
    dom = np.zeros(n)
    f0v = np.nan_to_num(f0, nan=0.0)
    binw = freqs[1]
    for k in range(1, 9):
        idx = np.round(f0v * k / binw).astype(int)
        ok = (f0v > 0) & (idx + 1 < len(freqs))
        idx = np.clip(idx, 1, len(freqs) - 2)
        cols = np.arange(n)
        h = np.maximum(np.maximum(S[idx - 1, cols], S[idx, cols]), S[idx + 1, cols])
        dom += np.where(ok, h, 0)
    dom = np.clip(dom * 3.0 / tot, 0, 1)
    onsets = set(librosa.onset.onset_detect(y=y, sr=sr, hop_length=hop, backtrack=True, units="frames"))
    t = librosa.frames_to_time(np.arange(n), sr=sr, hop_length=hop)
    notes, cur, st = [], None, 0
    for i in range(n + 1):
        v = sm[i] if i < n else np.nan
        split = i in onsets and cur is not None and not np.isnan(v)
        if cur is None:
            if not np.isnan(v):
                cur, st = v, i
        elif np.isnan(v) or v != cur or split:
            t0, t1 = t[st], t[min(i, n - 1)]
            if t1 - t0 >= 0.07:
                amp = float(np.mean(e[st:i])) / (np.max(e) + 1e-9)
                seg = r[st:i]
                agree = float(np.mean(seg == cur)) if len(seg) else 0.0
                conf = float(np.nanmean(prob[st:i])) * (0.5 + 0.5 * agree) if i > st else 0.0
                if mono and i > st:
                    # 一個人唱：音高很穩就算有把握（pyin 對高音的機率常常偏低）
                    stab = float(np.mean(np.abs(midi[st:i] - cur) < 0.5))
                    pm = float(np.nanmean(prob[st:i]))
                    conf = pm if pm < 0.15 else max(conf, 0.4 * pm + 0.6 * stab)
                d_ = float(np.mean(dom[st:i])) if i > st else 0.0
                notes.append((float(t0), float(t1), int(cur), amp, round(conf, 3), round(d_, 3)))
            cur, st = (None, i) if np.isnan(v) else (v, i)
    # 很短的縫補起來
    out = []
    for nt in notes:
        if out and nt[0] - out[-1][1] < 0.05:
            out[-1] = (out[-1][0], nt[0]) + tuple(out[-1][2:])
        out.append(nt)
    return out


def octave_fix(mel, bp_events, wide=True):
    """主旋律追蹤偶爾差一個八度：拿 basic-pitch 的結果對照。
    看哪個八度有「跟這個音同時起音、而且夠大聲」的音（伴奏長音不算）"""
    out = []
    for s0, e0, p, a, *rest in mel:
        dur = e0 - s0

        def support(q):
            best = 0.0
            for s1, e1, p1, a1, *_ in bp_events:
                if p1 != q:
                    continue
                ov = min(e0, e1) - max(s0, s1)
                if ov < 0.4 * dur:
                    continue
                sync = 1.0 if abs(s1 - s0) < 0.1 else 0.35
                best = max(best, a1 * sync)
            return best
        # 也會抓到「1/3、1/4 的假低音」（差八度+五度、兩個八度）
        cands = {q: support(q) for q in ((p, p + 12, p - 12, p + 19, p + 24) if wide else (p, p + 12, p - 12))}
        best = max(cands, key=cands.get)
        if best != p and cands[best] > 1.2 * cands[p] + 1e-6:
            p = best
            rest = [round(rest[0] * 0.8, 3)] + list(rest[1:]) if rest else rest
        out.append((s0, e0, p, a, *rest))
    return out


def drop_quiet(mel, ratio=0.4):
    """獨奏休息時，追蹤器會去抓伴奏：太小聲的音丟掉"""
    if len(mel) < 4:
        return mel
    med = float(np.median([m[3] for m in mel]))
    return [m for m in mel if m[3] >= med * ratio]


def drop_unsure(mel):
    """獨奏沒在吹的時候：追蹤器幾乎沒把握（conf 很低）、或者那個音不突出（在抓伴奏和弦裡的某個音）"""
    if len(mel) < 6:
        return mel
    doms = np.array([m[5] for m in mel])
    ref = float(np.percentile(doms, 75))
    out = []
    for m in mel:
        conf, d_ = m[4], m[5]
        if conf < 0.06:
            continue
        if d_ < ref * 0.45 and conf < 0.5:
            continue
        out.append(m)
    # 零星的孤兒音（前後 2 秒都沒有別的音）多半是誤抓
    keep = []
    for i, m in enumerate(out):
        near = [o for j, o in enumerate(out) if j != i and abs(o[0] - m[0]) < 2.0]
        if near or m[4] > 0.6:
            keep.append(m)
    return keep


def is_monophonic(path, secs=60):
    """是不是只有一個聲音（一個人唱/哼、一支樂器）：有聲音的地方，大部分都能抓到清楚的單一音高"""
    try:
        y, sr = librosa.load(path, sr=16000, mono=True, duration=secs)
        from scipy.signal import butter, sosfilt
        y = sosfilt(butter(6, 72, "highpass", fs=sr, output="sos"), y)
        f0, vf, vp = librosa.pyin(y, fmin=70, fmax=1400, sr=sr, frame_length=1024, hop_length=320)
        e = librosa.feature.rms(y=y, frame_length=1024, hop_length=320)[0][: len(vp)]
        loud = e > np.percentile(e, 95) * 0.15
        if loud.sum() < 30:
            return False
        frac = float(np.mean(vp[loud] > 0.5))
        return frac > 0.6
    except Exception:
        return False


def lead_from(wav, low, mono=False):
    if mono:
        mel = melody_pyin(wav, low=low, mono=True)
        if len(mel) < 4:
            return [m[:5] for m in mel]
        bp = transcribe(wav)
        mel = [m for m in octave_fix(mel, bp, wide=False) if m[4] >= 0.12]   # 沒把握的（氣音、雜音）丟掉
        # 很短的滑音／裝飾（不到 0.12 秒、緊接著下一個音、音高差 2 個半音內）→ 併進下一個音
        out = []
        for i, m in enumerate(mel):
            nx = mel[i + 1] if i + 1 < len(mel) else None
            if nx and m[1] - m[0] < 0.12 and nx[0] - m[1] < 0.04 and abs(nx[2] - m[2]) <= 2:
                mel[i + 1] = (m[0],) + tuple(nx[1:])
                continue
            out.append(m)
        return [m[:5] for m in out]
    mel = melody_pyin(wav, low=low)
    if len(mel) < 8:
        return mel
    bp = transcribe(wav)
    mel = drop_unsure(octave_fix(mel, bp))
    return [m[:5] for m in drop_quiet(mel)]


# ---------------------------------------------------------------- 雜音過濾
# 各聲部合理音域（實際音高 MIDI）
RANGES = {"lead": (40, 96), "other": (40, 93), "guitar": (40, 88), "piano": (28, 105), "bass": (28, 67)}


def frame_rms(path, hop=512):
    y, sr = librosa.load(path, sr=SR_TRANS, mono=True)
    return librosa.feature.rms(y=y, hop_length=hop)[0], sr / hop


def activity_gate(ev, path, rel=0.12):
    """這一軌在這個音的時候其實沒什麼聲音（只有漏進來的雜音）→ 丟掉"""
    if not ev:
        return ev
    r, fps = frame_rms(path)
    ref = float(np.percentile(r, 95)) + 1e-9
    out = []
    for e in ev:
        a, b = int(e[0] * fps), max(int(e[0] * fps) + 1, int(e[1] * fps))
        if float(np.mean(r[a:b + 1])) >= ref * rel:
            out.append(e)
    return out


def music_span(paths):
    """真正開始演奏 / 結束的時間：前後的觀眾聲、掌聲不算。
    音樂＝夠大聲而且有音高（頻譜不平）；雜音是寬頻的（頻譜很平）"""
    acc = None
    for pth in paths:
        y, _ = librosa.load(pth, sr=SR_TRANS, mono=True)
        acc = y if acc is None else acc[: len(y)] + y[: len(acc)]
    if acc is None:
        return 0.0, 1e9
    hop = 512
    r = librosa.feature.rms(y=acc, hop_length=hop)[0]
    fl = librosa.feature.spectral_flatness(y=acc, hop_length=hop)[0]
    S = np.abs(librosa.stft(acc, n_fft=2048, hop_length=hop))
    ch = librosa.feature.chroma_stft(S=S ** 2, sr=SR_TRANS)
    # 有音高：12 個音裡最大的明顯比平均大
    ton = ch.max(0) / (ch.mean(0) + 1e-9)
    n = min(len(r), len(fl), len(ton))
    r, fl, ton = r[:n], fl[:n], ton[:n]
    ref = float(np.percentile(r, 95)) + 1e-9
    mus = (r > ref * 0.1) & (fl < 0.05) & (ton > 2.2)
    fps = SR_TRANS / hop
    w = int(1.5 * fps)
    if n < w * 2:
        return 0.0, 1e9
    frac = np.convolve(mus.astype(float), np.ones(w) / w, mode="same")
    on = np.where(frac > 0.6)[0]
    if not len(on):
        return 0.0, 1e9
    st = max(0.0, (on[0] - w / 2) / fps - 0.3)
    en = (on[-1] + w / 2) / fps + 0.6
    return st, en


def clean_part(pid, ev, path=None, span=None):
    lo, hi = RANGES.get(pid, (21, 108))
    ev = [e for e in ev if lo <= e[2] <= hi]
    if span:
        ev = [e for e in ev if e[0] >= span[0] and e[0] <= span[1]]
    if path and pid != "lead":
        ev = activity_gate(ev, path)
    return ev


# ---------------------------------------------------------------- 整理
def skyline(events, highest=True):
    ev = sorted(events, key=lambda e: (e[0], -e[2] if highest else e[2]))
    out = []
    for s, e, p, a, *rc in ev:
        if out and s < out[-1][1] - 0.03:
            ps, pe, pp, pa, *prc = out[-1]
            better = (p > pp) if highest else (p < pp)
            if s - ps < 0.06:
                if better:
                    out[-1] = (ps, max(e, pe), p, a, *rc)
                continue
            if better or a > pa * 1.5:
                out[-1] = (ps, s, pp, pa, *prc)
                out.append((s, e, p, a, *rc))
            continue
        out.append((s, e, p, a, *rc))
    return [n for n in out if n[1] - n[0] > 0.04]


HARMONICS = (12, 19, 24, 28, 31, 34, 36)


def drop_harmonics(events):
    """去掉泛音假音：同時有一個低八度/十二度…而且比較大聲的音，就是泛音"""
    ev = sorted(events)
    keep = []
    for i, (s, e, p, a, *_) in enumerate(ev):
        fake = False
        for s2, e2, p2, a2, *_ in ev[max(0, i - 40): i + 40]:
            d = p - p2
            if d in HARMONICS or (d > 0 and any(abs(d - h) <= 0 for h in HARMONICS)):
                ov = min(e, e2) - max(s, s2)
                if ov > 0.5 * (e - s) and a2 >= a * 0.6:
                    fake = True
                    break
        if not fake:
            keep.append((s, e, p, a))
    return keep


def clean_mono(ev, key_pcs=None):
    """顫音/滑音切碎的短音併回去"""
    out = []
    for s, e, p, a, *rc in sorted(ev):
        if out:
            ps, pe, pp, pa, *prc = out[-1]
            gap = s - pe
            if p == pp and gap < 0.12:
                out[-1] = (ps, max(e, pe), pp, max(a, pa), *prc); continue
            if e - s < 0.12 and abs(p - pp) <= 1 and gap < 0.08:
                out[-1] = (ps, max(e, pe), pp, pa, *prc); continue
            if key_pcs is not None and p % 12 not in key_pcs and e - s < 0.1 and a < pa:
                continue
        out.append((s, e, p, a, *rc))
    res = []
    for i, n in enumerate(out):
        if i + 1 < len(out) and n[1] - n[0] < 0.08 and abs(n[2] - out[i + 1][2]) <= 1:
            continue
        res.append(n)
    return res


def scale_pcs(key_pc, mode):
    steps = [0, 2, 4, 5, 7, 9, 11] if mode == "major" else [0, 2, 3, 5, 7, 8, 10, 11]
    return {(key_pc + x) % 12 for x in steps}


def estimate_key(events):
    s = stream.Stream()
    for st, e, p, a, *_ in sorted(events, key=lambda x: -x[3])[:3000]:
        s.append(note.Note(p, quarterLength=max(0.25, min(4, (e - st) * 2))))
    k = s.analyze("key")
    return k.tonic.pitchClass, k.mode


# ---------------------------------------------------------------- 節奏：跟著拍子走（自由速度也能對）
class BeatGrid:
    def __init__(self, beat_times, bpm_fixed=None, origin=0.0):
        self.fixed = bpm_fixed
        self.origin = origin
        if bpm_fixed:
            self.bpm = bpm_fixed
            return
        bt = np.asarray(beat_times, dtype=float)
        if len(bt) < 4:
            raise ValueError("拍點太少")
        self.bt = bt
        d = np.diff(bt)
        self.bpm = float(60.0 / np.median(d))
        self.d0, self.d1 = float(np.median(d[:8])), float(np.median(d[-8:]))

    def pos(self, t):
        """秒 -> 第幾拍（小數）"""
        if self.fixed:
            return (t - self.origin) * self.fixed / 60.0
        bt = self.bt
        if t <= bt[0]:
            return (t - bt[0]) / self.d0
        if t >= bt[-1]:
            return len(bt) - 1 + (t - bt[-1]) / self.d1
        return float(np.interp(t, bt, np.arange(len(bt))))


def beat_track(y, sr):
    tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time", tightness=80)
    bpm = float(np.atleast_1d(tempo)[0])
    # 抒情曲常被抓成兩倍快：拍子間隔太短就隔一個取一個
    if bpm > 140 and len(beats) > 8:
        beats = beats[::2]
    return beats


def quantize(events, grid, g=2, mono=False, max_poly=4, shift_beats=0.0):
    """回傳 [(起點格, 長度格, [midi])]，g=每拍幾格"""
    groups = {}
    for s, e, p, a, *rc in events:
        a_ = int(round((grid.pos(s) - shift_beats) * g))
        b_ = max(a_ + 1, int(round((grid.pos(e) - shift_beats) * g)))
        if a_ < 0:
            continue
        conf = rc[0] if rc else min(1.0, a * 1.6)
        groups.setdefault(a_, []).append((p, b_, a, conf))
    on = sorted(groups)
    seq = []
    for i, a_ in enumerate(on):
        gg = sorted(groups[a_], key=lambda x: -x[2])[: (1 if mono else max_poly)]
        end = max(x[1] for x in gg)
        nxt = on[i + 1] if i + 1 < len(on) else end
        end = min(end, nxt)
        if 0 < nxt - end <= 1:
            end = nxt
        seq.append((a_, end - a_, sorted({x[0] for x in gg}), round(min(x[3] for x in gg), 3)))
    return seq


# ---------------------------------------------------------------- 樂譜
def _instrument(pd, part_name):
    if "Trumpet" in pd["name"]:
        inst = instrument.Trumpet()
    elif pd["kind"] == "piano":
        inst = instrument.Piano()
    elif pd["kind"] == "bass":
        inst = instrument.ElectricBass()
    elif "吉他" in pd["name"]:
        inst = instrument.ElectricGuitar()
    else:
        inst = instrument.Instrument()
    inst.partName = part_name
    inst.partAbbreviation = pd["short"]
    inst.transposition = None
    return inst


def speller(ks):
    """依調號拼音名：調內音用調號的升降，調外音照調號方向（降號調用降、升號調用升）"""
    from music21 import pitch as m21pitch
    names = {}
    for pt in ks.getScale("major" if ks.mode == "major" else "minor").getPitches("C4", "B4"):
        names[pt.pitchClass] = pt.name
    use_flat = ks.sharps < 0 or (ks.sharps == 0 and ks.mode == "minor")
    chrom_f = ["C", "D-", "D", "E-", "E", "F", "G-", "G", "A-", "A", "B-", "B"]
    chrom_s = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

    def spell(m):
        pc = m % 12
        nm = names.get(pc) or (chrom_f if use_flat else chrom_s)[pc]
        pt = m21pitch.Pitch(nm)
        pt.octave = 4
        pt.octave += (m - pt.midi) // 12
        if pt.midi != m:  # Cb / B# 這種跨八度的
            pt.octave += (m - pt.midi) // 12
        return pt
    return spell


def _fill(part, seq, g, written, total, ks=None):
    q = 1.0 / g
    end = 0
    sp = speller(ks) if ks is not None else None
    for a_, l, ps, *_ in seq:
        ps = [m + written for m in ps]
        if sp:
            pts = [sp(m) for m in ps]
            el = note.Note(pts[0]) if len(pts) == 1 else chord.Chord(pts)
        else:
            el = note.Note(ps[0]) if len(ps) == 1 else chord.Chord(ps)
        el.quarterLength = l * q
        if len(_) > 1 and isinstance(_[1], str) and _[1]:
            el.lyric = _[1]
        part.insert(a_ * q, el)
        end = max(end, a_ + l)
    if end < total:
        part.insert(end * q, note.Rest(quarterLength=(total - end) * q))


def _pick_clef(seq, kind):
    if kind == "bass":
        return clef.BassClef()
    if seq:
        med = np.median([np.mean(c) for _, _, c, *_ in seq])
        if med < 55:
            return clef.BassClef()
    return clef.TrebleClef()


def make_parts(pid, seq, g, beats, key_pc, mode, bpm, total, first):
    """回傳 music21 Part 列表（鋼琴是兩行）"""
    pd = PART_DEFS[pid]
    w = pd["written"]
    ks = m21key.Key(NOTE_NAMES[(key_pc + (w % 12)) % 12], mode)

    def head(p, cl, name):
        p.partName = name
        p.partAbbreviation = pd["short"]
        p.insert(0, _instrument(pd, name))
        p.insert(0, cl)
        p.insert(0, ks)
        p.insert(0, meter.TimeSignature(f"{beats}/4"))
        if first:
            p.insert(0, m21tempo.MetronomeMark(number=round(bpm)))

    if pd["kind"] == "piano":
        rh = [(a, l, [m for m in c if m >= 60]) for a, l, c, *_ in seq]
        lh = [(a, l, [m for m in c if m < 60]) for a, l, c, *_ in seq]
        p1, p2 = stream.PartStaff(), stream.PartStaff()
        head(p1, clef.TrebleClef(), pd["name"])
        head(p2, clef.BassClef(), pd["name"] + "（左手）")
        _fill(p1, [x for x in rh if x[2]], g, 0, total, ks)
        _fill(p2, [x for x in lh if x[2]], g, 0, total, ks)
        return [p1, p2]
    p = stream.Part()
    cl = clef.TrebleClef() if pd["clef"] == "treble" else clef.BassClef() if pd["clef"] == "bass" else _pick_clef(seq, pd["kind"])
    head(p, cl, pd["name"])
    _fill(p, seq, g, w, total, ks)
    return [p]


def notate(parts, title, subtitle):
    sc = stream.Score()
    sc.metadata = metadata.Metadata()
    sc.metadata.title = title
    sc.metadata.movementName = subtitle
    sc.metadata.composer = "HJ 扒譜（AI 自動轉譜，請對照原曲修正）"
    made = []
    for p in parts:
        try:
            mp = p.makeNotation(inPlace=False)
        except Exception:
            mp = p.makeMeasures()
        made.append(mp)
        sc.insert(0, mp)
    # 鋼琴兩行加大括號
    pianos = [m for m in made if isinstance(m, stream.PartStaff)]
    if len(pianos) == 2:
        sc.insert(0, layout.StaffGroup(pianos, symbol="brace", barTogether=True))
    return sc


def concert_midi(spec, g, beats, bpm, path):
    """MIDI 用實際音高"""
    sc = stream.Score()
    q = 1.0 / g
    for pid, seq in spec:
        p = stream.Part()
        p.insert(0, _instrument(PART_DEFS[pid], PART_DEFS[pid]["name"]))
        p.insert(0, m21tempo.MetronomeMark(number=round(bpm)))
        for a_, l, ps, *_ in seq:
            el = note.Note(ps[0]) if len(ps) == 1 else chord.Chord(ps)
            el.quarterLength = l * q
            p.insert(a_ * q, el)
        sc.insert(0, p)
    sc.write("midi", fp=path)


# ---------------------------------------------------------------- 輸出：網頁預覽 + PDF
def render_html(xml_paths, html_path, title):
    import verovio
    tk = verovio.toolkit()
    tk.setOptions({"pageWidth": 2100, "pageHeight": 2970, "scale": 50, "adjustPageHeight": False,
                   "header": "auto", "footer": "none", "breaks": "auto", "mmOutput": False,
                   "pageMarginLeft": 60, "pageMarginRight": 60, "pageMarginTop": 60})
    pages = []
    for label, xp in xml_paths:
        if not tk.loadData(Path(xp).read_text(encoding="utf-8")):
            continue
        for i in range(1, tk.getPageCount() + 1):
            pages.append((label, i, tk.renderToSVG(i)))
    css = ("body{margin:0;background:#888;font-family:'Microsoft JhengHei',sans-serif}"
           ".pg{background:#fff;width:210mm;height:296mm;overflow:hidden;margin:10px auto;box-shadow:0 2px 8px #0004;"
           "position:relative;break-after:page}.pg:last-child{break-after:auto}.pg svg{width:210mm;height:296mm}"
           ".tag{position:absolute;right:8mm;top:5mm;font-size:11px;color:#888}"
           "#bar{position:sticky;top:0;background:#222;color:#fff;padding:8px 14px;font-size:14px;z-index:9}"
           "#bar a{color:#9cf;margin-right:12px}"
           "@media print{body{background:#fff}#bar{display:none}.pg{margin:0;box-shadow:none}"
           "@page{size:A4;margin:0}}")
    labels = []
    for l, _, _ in pages:
        if l not in labels:
            labels.append(l)
    nav = " ".join(f'<a href="#{i}">{l}</a>' for i, l in enumerate(labels))
    body = []
    for l, i, svg in pages:
        anchor = f' id="{labels.index(l)}"' if i == 1 else ""
        body.append(f'<div class="pg"{anchor}><div class="tag">{l}　第 {i} 頁</div>{svg}</div>')
    html = (f'<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><title>{title}</title>'
            f'<style>{css}</style></head><body><div id="bar">{title}　｜　{nav}　｜　Ctrl+P 列印</div>'
            + "".join(body) + "</body></html>")
    Path(html_path).write_text(html, encoding="utf-8")
    return len(pages)


def render_live(xml_path, staff_labels, title):
    """給即時寫譜畫面用：一長條的 SVG + 每個音出現的時間順序"""
    import json as _json
    import verovio
    tk = verovio.toolkit()
    tk.setOptions({"pageWidth": 3000, "pageHeight": 60000, "adjustPageHeight": True, "scale": 36,
                   "breaks": "auto", "header": "none", "footer": "none", "pageMarginTop": 40,
                   "pageMarginLeft": 40, "pageMarginRight": 40, "svgViewBox": True})
    tk.loadData(Path(xml_path).read_text(encoding="utf-8"))
    svgs = [tk.renderToSVG(i) for i in range(1, tk.getPageCount() + 1)]
    tm = tk.renderToTimemap({"includeRests": False, "includeMeasures": False})
    if isinstance(tm, str):
        tm = _json.loads(tm)
    order = []
    for ev in tm:
        on = ev.get("on") or []
        if on:
            order.append([ev.get("qstamp", 0), on])
    return {"svgs": svgs, "order": order, "staves": staff_labels, "title": title}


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


def html_to_pdf(html_path, pdf_path):
    b = find_edge()
    if not b:
        return False
    tmp = tempfile.mkdtemp(prefix="hjpdf_")
    subprocess.run([b, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={tmp}",
                    f"--print-to-pdf={pdf_path}", Path(html_path).resolve().as_uri()],
                   timeout=180, creationflags=NO_WINDOW, capture_output=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return os.path.exists(pdf_path)


# ---------------------------------------------------------------- 主流程
def safe_name(t):
    t = "".join("_" if c in '\\/:*?"<>|' else c for c in t).strip(" .")
    return (t or "未命名")[:60]


def envelope(y, n=800):
    k = max(1, len(y) // n)
    e = np.abs(y[: k * n]).reshape(-1, k).max(1)
    return [round(float(v), 3) for v in e / (e.max() + 1e-9)]


def run(audio, outdir=None, bpm=None, beats=4, start=None, end=None, grid=2,
        separate_on=True, log=log_default, pdf=True, emit=_noop, title=None, source=None, ensemble="auto"):
    """beats=0 -> 自動判斷拍號"""
    audio_source = source or audio
    title = safe_name(title or os.path.splitext(os.path.basename(audio))[0])
    outdir = Path(outdir or Path(audio).resolve().parent / f"{title}_譜")
    outdir.mkdir(parents=True, exist_ok=True)
    stemdir = outdir / "分軌音檔"

    emit("stage", {"stage": "load"})
    log("▶ 讀音檔...")
    mix = load_mix(audio, start, end)
    mono = librosa.resample(mix.mean(0), orig_sr=44100, target_sr=SR_TRANS)
    emit("wave", {"env": envelope(mono), "dur": len(mono) / SR_TRANS, "title": title})

    def send_notes(pid, ev):
        emit("notes", {"part": pid, "name": PART_DEFS[pid]["name"],
                       "notes": [[round(a, 3), round(b, 3), int(p)] for a, b, p, *_ in ev]})

    events = {}
    drums_y = None
    lead_vocal = False
    srcmap = {}
    solo_voice = False
    if separate_on and ensemble == "auto":
        tmpm = outdir / "_check.wav"
        sf.write(tmpm, mono, SR_TRANS)
        solo_voice = is_monophonic(str(tmpm))
        tmpm.unlink()
        if solo_voice:
            log("  只有一個聲音（唱、哼或一支樂器）→ 不用分樂器，直接抓旋律")
            separate_on = False
    if separate_on:
        emit("stage", {"stage": "separate"})
        stems = separate(mix, str(stemdir), log, emit)
        emit("stage", {"stage": "transcribe"})
        en = {k: rms(v) for k, v in stems.items()}
        loud = max(v for k, v in en.items() if k != "drums")
        if "drums" in stems and en["drums"] > loud * 0.1:
            drums_y, _ = librosa.load(stems["drums"], sr=SR_TRANS)
        # 獨奏：人聲軌有東西就用它；沒有就從管樂軌抓最高聲部
        lead_src = "vocals" if en.get("vocals", 0) > loud * 0.12 else None
        plan = [("lead", lead_src), ("other", "other"), ("guitar", "guitar"), ("piano", "piano"), ("bass", "bass")]
        for pid, src in plan:
            if src is None or src not in stems:
                continue
            if en[src] < loud * 0.08:
                log(f"  {PART_DEFS[pid]['name']}：幾乎沒聲音，略過")
                continue
            log(f"▶ 轉譜：{PART_DEFS[pid]['name']}...")
            kind = PART_DEFS[pid]["kind"]
            emit("part", {"part": pid, "name": PART_DEFS[pid]["name"]})
            if kind == "melody":
                ev = lead_from(stems[src], "C3")
                if len(ev) >= 8:
                    events[pid] = ev
                    srcmap[pid] = stems[src]
                    send_notes(pid, ev)
                    lead_vocal = src == "vocals"
                continue
            ev = transcribe(stems[src], fmax=400 if kind == "bass" else None,
                            onset=0.55 if kind == "poly" else 0.5)
            ev = drop_harmonics(ev)
            if kind == "melody":
                ev = skyline(ev, True)
            elif kind == "bass":
                ev = skyline([e for e in ev if e[2] < 64], False)
            elif kind == "poly":
                ev = [e for e in ev if e[3] > 0.25]
            if len(ev) >= 8:
                events[pid] = ev
                srcmap[pid] = stems[src]
                send_notes(pid, ev)
            else:
                log("    音太少，略過")
        if "lead" not in events:
            log("  （獨奏混在其他軌裡：去掉鼓和貝斯後，用「主旋律追蹤」抓最突出的那條線）")
            mel_src = [stems[k] for k in ("other", "guitar", "piano", "vocals") if k in stems]
            acc = None
            for pth in mel_src:
                y_, _ = sf.read(pth, dtype="float32")
                acc = y_ if acc is None else acc + y_
            os.makedirs(stemdir, exist_ok=True)
            lead_wav = os.path.join(str(stemdir), "旋律樂器合併.wav")
            sf.write(lead_wav, acc, 44100)
            emit("part", {"part": "lead", "name": PART_DEFS["lead"]["name"]})
            ev = lead_from(lead_wav, "E3")
            if len(ev) >= 8:
                events["lead"] = ev
                srcmap["lead"] = lead_wav
                send_notes("lead", ev)
        # 雜音過濾：開頭結尾的觀眾聲、漏音、吹不出來的音域
        try:
            span = music_span([v for k, v in stems.items() if k != "drums"])
            if span[0] > 0.5:
                log(f"  音樂從 {span[0]:.1f} 秒開始（前面的觀眾聲、雜音不扒）")
            for pid in list(events):
                n0 = len(events[pid])
                events[pid] = clean_part(pid, events[pid], srcmap.get(pid), span)
                if n0 - len(events[pid]) > 0:
                    log(f"  {PART_DEFS[pid]['name']}：去掉 {n0 - len(events[pid])} 個雜音/漏音")
                if len(events[pid]) < 8:
                    del events[pid]
        except Exception as e:
            log(f"  （雜音過濾失敗：{e}）")
    else:
        tmp = outdir / "_mix.wav"
        sf.write(tmp, mix.T, 44100)
        log("▶ 轉譜（不分軌，只抓主旋律）...")
        emit("stage", {"stage": "transcribe"})
        emit("part", {"part": "lead", "name": PART_DEFS["lead"]["name"]})
        events["lead"] = lead_from(str(tmp), "C2" if solo_voice else "C3", mono=solo_voice)
        tmp.unlink()
        if solo_voice and events["lead"]:
            med = float(np.median([e[2] for e in events["lead"]]))
            if med < 58:
                events["lead"] = [(a, b, p + 12) + tuple(r) for a, b, p, *r in events["lead"]]
                log("  人聲比較低：整條旋律升高八度，小號比較好吹（不要的話全選按 Shift+↓）")
        send_notes("lead", events["lead"])

    if not events:
        raise RuntimeError("沒有抓到任何音")
    import analysis
    import project as proj
    all_ev = [e for v in events.values() for e in v]
    key_pc, kmode = estimate_key(all_ev)
    pcs = scale_pcs(key_pc, kmode)
    for pid in ("lead", "bass"):
        if pid in events:
            events[pid] = clean_mono(events[pid], pcs)

    # ---- 拍子、拍號、強拍
    emit("stage", {"stage": "beat"})
    first_t = min(e[0] for e in all_ev)
    src = drums_y if drums_y is not None else mono
    if bpm:
        bg = BeatGrid(None, bpm_fixed=bpm, origin=first_t)
        n_beats = int((len(mono) / SR_TRANS - first_t) * bpm / 60) + 8
        beat_secs = np.array([first_t + i * 60 / bpm for i in range(n_beats)])
    else:
        bt = beat_track(src, SR_TRANS)
        try:
            bg = BeatGrid(bt)
            beat_secs = np.asarray(bt)
        except ValueError:
            bg = BeatGrid(None, bpm_fixed=90, origin=first_t)
            beat_secs = np.array([first_t + i * 60 / 90 for i in range(int(len(mono) / SR_TRANS * 1.5) + 8)])
    bass_on = [e[0] for e in events.get("bass", [])]
    if not beats:
        beats, phase = analysis.detect_meter(src, beat_secs, bass_on)
        log(f"  自動判斷拍號：{beats}/4")
    else:
        _, phase = analysis.detect_meter(src, beat_secs, bass_on) if len(beat_secs) >= 16 else (4, 0)
        phase = phase % beats
    first_beat = int(np.floor(bg.pos(first_t) + 0.25)) if not bpm else 0
    if bpm:
        shift = 0.0
    else:
        # 第一小節從強拍開始（前面有弱起的話會自動留休止）
        fb = first_beat - ((first_beat - phase) % beats)
        shift = float(fb)
    log(f"  調：{NOTE_NAMES[key_pc]} {'大調' if kmode == 'major' else '小調'}　速度約 {bg.bpm:.0f}　{beats}/4"
        + ("　（跟著實際拍子對齊，自由速度也 OK）" if not bpm else ""))

    def beat_time(b):
        """樂譜上的第 b 拍（從 0 開始）是音檔的第幾秒"""
        x = b + shift
        if bg.fixed:
            return bg.origin + x * 60.0 / bg.fixed
        bt_ = bg.bt
        if x <= 0:
            return float(bt_[0] + x * bg.d0)
        if x >= len(bt_) - 1:
            return float(bt_[-1] + (x - len(bt_) + 1) * bg.d1)
        return float(np.interp(x, np.arange(len(bt_)), bt_))

    unit_time = lambda u: beat_time(u / grid)

    spec = []
    for pid in ORDER:
        if pid not in events:
            continue
        kind = PART_DEFS[pid]["kind"]
        seq = quantize(events[pid], bg, grid, mono=kind in ("melody", "bass"),
                       max_poly=3 if kind == "poly" else 5, shift_beats=shift)
        if seq:
            spec.append((pid, seq))
    bar = beats * grid
    total = max(a + l for _, seq in spec for a, l, *_ in seq)
    total = ((total + bar - 1) // bar) * bar
    n_bars = total // bar

    # ---- 和弦、段落
    emit("stage", {"stage": "write"})
    log("▶ 抓和弦、分段落...")
    harm_y = mono
    if separate_on:
        hs = [stems[k] for k in ("other", "guitar", "piano", "bass") if k in stems]
        if hs:
            acc = None
            for pth in hs:
                y_, _ = librosa.load(pth, sr=SR_TRANS)
                acc = y_ if acc is None else acc[: len(y_)] + y_[: len(acc)]
            harm_y = acc
    bass_seq = [(a, l, ps[0]) for a, l, ps, *_ in dict(spec).get("bass", [])]
    try:
        # 只有一個聲音就沒有和弦可抓（硬抓會亂配）
        chords = [] if solo_voice else analysis.detect_chords(harm_y, unit_time, bar, n_bars, bass_seq)
    except Exception as e:
        log(f"  和弦失敗：{e}")
        chords = []
    lead_seq = dict(spec).get("lead") or spec[0][1]
    try:
        sections = analysis.detect_sections(mono, unit_time, bar, n_bars,
                                            (lead_seq[0][0], lead_seq[-1][0]) if lead_seq else None)
    except Exception as e:
        log(f"  段落失敗：{e}")
        sections = []
    log(f"  和弦 {len(chords)} 個、段落 {len(sections)} 段")
    emit("beats", {"bpm": round(bg.bpm), "key": NOTE_NAMES[key_pc] + ("" if kmode == "major" else "m"),
                   "meter": beats})

    # ---- 歌詞（主旋律是人聲時）
    lyric_units, lyric_src = [], None
    if separate_on and lead_vocal and "vocals" in stems:
        emit("stage", {"stage": "lyrics"})
        log("▶ 找歌詞...")
        try:
            import lyrics as L
            # 語音辨識模型已經下載過才自動聽；沒有的話只找 YouTube 字幕（不要一扒譜就下載 480MB）
            lyric_units, lyric_src = L.get_units(
                audio_source, stems["vocals"] if L.whisper_ready() else None, outdir / "_字幕", log)
            if lyric_units:
                log(f"  歌詞來源：{lyric_src}（{len(lyric_units)} 個字）")
            elif not L.whisper_ready():
                log("  沒找到字幕。這首有人唱的話，可以到譜面按「🎤 歌詞」→「自動抓歌詞」用語音辨識聽")
        except Exception as e:
            log(f"  歌詞失敗：{e}")

    # ---- 播放用音檔（mp3）
    log("▶ 準備播放用的音檔...")
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    audio = {}
    try:
        tmpmix = outdir / "_mix.wav"
        sf.write(tmpmix, mix.T, 44100)
        proj.to_mp3(tmpmix, outdir / "原曲.mp3", ff)
        tmpmix.unlink()
        audio["mix"] = "原曲.mp3"
        if separate_on:
            stemdir.mkdir(parents=True, exist_ok=True)
            zh = {"vocals": "主旋律", "drums": "鼓", "bass": "貝斯", "guitar": "吉他", "piano": "鋼琴", "other": "管樂其他"}
            for k, pth in stems.items():
                dst = stemdir / f"{zh.get(k, k)}.mp3"
                proj.to_mp3(pth, dst, ff)
                os.remove(pth)
                audio[k] = f"分軌音檔/{dst.name}"
            for extra in stemdir.glob("*.wav"):
                extra.unlink()
    except Exception as e:
        log(f"  音檔轉檔失敗：{e}")

    # ---- 存成專案
    parts = []
    for pid, seq in spec:
        pd = PART_DEFS[pid]
        parts.append({
            "id": pid, "name": pd["name"].replace(" B♭ Trumpet", ""), "kind": pd["kind"],
            "inst": "bb" if pid == "lead" else ("bass" if pid == "bass" else ("guitar" if pid == "guitar" else "c")),
            "notes": [{"id": f"{pid}{i}", "a": int(a), "l": int(l), "p": [int(x) for x in ps], "c": float(c)}
                      for i, (a, l, ps, c) in enumerate(seq)]})
    if lyric_units:
        import lyrics as L
        for p in parts:
            if p["id"] == "lead":
                mp = L.align(lyric_units, p["notes"], unit_time)
                for n in p["notes"]:
                    if n["id"] in mp:
                        n["ly"] = mp[n["id"]]
                log(f"  歌詞對上 {len(mp)} 個音")
                if mp:
                    p["name"] = "主唱旋律"
    # 管樂團？（標題有「吹奏楽」之類，或是幾乎沒有吉他、人聲）
    band = ensemble == "band"
    if ensemble == "auto":
        kw = re.search(r"吹奏楽|吹奏樂|管樂|管楽|wind ?(ensemble|orchestra|band)|concert band|symphonic band|brass band|marching|吹奏部", title + " " + str(audio_source), re.I)
        weak = False
        try:
            # 管樂團的特徵：幾乎所有聲音都被分到「管樂其他」，吉他、鋼琴、人聲都只剩漏音（小 10dB 以上）
            weak = (en.get("other", 0) >= loud * 0.99 and not lyric_units
                    and all(en.get(k, 0) < loud * 0.3 for k in ("guitar", "piano", "vocals")))
        except Exception:
            pass
        band = bool(kw) or weak
    if band:
        log("  看起來是管樂團：譜面會照音域分成長笛、豎笛、薩克斯、法國號、上低音號、長號、低音號（可以改回來）")
    data = {
        "title": title, "source": str(audio_source), "ensemble": "band" if band else "pop",
        "grid": grid, "beats": beats, "key": key_pc, "mode": kmode, "bpm": round(bg.bpm, 1),
        "transpose": 0, "dur": round(len(mono) / SR_TRANS, 2),
        "beat_times": [round(beat_time(b), 4) for b in range(total // grid + 2)],
        "parts": parts, "chords": chords, "sections": sections, "audio": audio,
    }
    pid_ = proj.create(outdir, data)

    # ---- 順便輸出 MusicXML / MIDI（給 MuseScore 用）
    files = {}
    try:
        all_parts = []
        for i, (pid, seq) in enumerate(spec):
            all_parts += make_parts(pid, seq, grid, beats, key_pc, kmode, bg.bpm, total, first=(i == 0))
        score = notate(all_parts, title, "總譜 Full Score")
        xml_full = outdir / f"{title}_總譜.musicxml"
        score.write("musicxml", fp=str(xml_full))
        files["總譜"] = str(xml_full)
        mid = outdir / f"{title}_實際音高.mid"
        concert_midi(spec, grid, beats, bg.bpm, str(mid))
        files["MIDI"] = str(mid)
    except Exception as e:
        log(f"  MusicXML 輸出失敗：{e}")

    emit("project", {"id": pid_})
    emit("stage", {"stage": "done"})
    log("\n✅ 完成！")
    emit("done", {"outdir": str(outdir), "files": files, "project": pid_})
    return str(outdir), files


# ---------------------------------------------------------------- 從專案匯出 MusicXML
INST_SHIFT = {"c": 0, "bb": 2, "bbcl": 2, "eb": 9, "tenor": 14, "f": 7, "tbn": 0, "guitar": 12, "bass": 12}
INST_SHORT = {"bb": "B♭", "bbcl": "B♭ Cl.", "eb": "E♭ A.Sax", "tenor": "B♭ T.Sax", "f": "F Hn.", "tbn": "Tbn."}


def export_musicxml(proj, parts_opt, transpose, path):
    g, beats = proj["grid"], proj["beats"]
    T = int(transpose or 0)
    bar = beats * g
    total = max([n["a"] + n["l"] for p in proj["parts"] for n in p["notes"]] + [proj.get("minUnits", 0), bar])
    total = ((total + bar - 1) // bar) * bar
    opts = parts_opt or [{"idx": i, "inst": p.get("inst", "c"), "visible": True} for i, p in enumerate(proj["parts"])]
    out = []
    first = True
    for po in opts:
        if not po.get("visible", True):
            continue
        part = proj["parts"][po["idx"]]
        shift = INST_SHIFT.get(po.get("inst", "c"), 0) + T
        ks = m21key.Key(NOTE_NAMES[(proj["key"] + shift) % 12], proj["mode"])
        seq = [(n["a"], n["l"], n["p"], n.get("c", 1), n.get("ly", "")) for n in sorted(part["notes"], key=lambda n: n["a"])]
        name = part["name"] + (" " + INST_SHORT[po["inst"]] if po.get("inst") in INST_SHORT else "")

        def mk(cl, nm, sq):
            p = stream.PartStaff() if part["kind"] == "piano" else stream.Part()
            p.partName = nm
            inst = instrument.Instrument()
            inst.partName = nm
            p.insert(0, inst)
            p.insert(0, cl)
            p.insert(0, ks)
            p.insert(0, meter.TimeSignature(f"{beats}/4"))
            if first:
                p.insert(0, m21tempo.MetronomeMark(number=round(proj.get("bpm") or 90)))
            _fill(p, sq, g, shift, total, ks)
            return p
        if part["kind"] == "piano":
            out.append(mk(clef.TrebleClef(), name, [(a, l, [m for m in c if m >= 60]) for a, l, c, *_ in seq if any(m >= 60 for m in c)]))
            out.append(mk(clef.BassClef(), name + "（左手）", [(a, l, [m for m in c if m < 60]) for a, l, c, *_ in seq if any(m < 60 for m in c)]))
        else:
            cl = clef.BassClef() if part["kind"] == "bass" or po.get("inst") in ("tbn", "bass") else _pick_clef([(a, l, [m + shift for m in c]) for a, l, c, *_ in seq], part["kind"])
            out.append(mk(cl, name, seq))
        first = False
    sc = notate(out, proj["title"], "")
    sc.write("musicxml", fp=str(path))
    return path
