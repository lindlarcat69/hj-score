"""音樂分析：拍號、強拍、和弦、段落"""
import numpy as np
import librosa

SR = 22050
HOP = 512

# 和弦樣板：名稱後綴 -> 音程
QUALS = [("", (0, 4, 7), 1.0), ("m", (0, 3, 7), 1.0), ("7", (0, 4, 7, 10), 0.94),
         ("maj7", (0, 4, 7, 11), 0.94), ("m7", (0, 3, 7, 10), 0.94), ("dim", (0, 3, 6), 0.9),
         ("sus4", (0, 5, 7), 0.88), ("m7b5", (0, 3, 6, 10), 0.88)]


def _templates():
    T = []
    for root in range(12):
        for q, ints, bias in QUALS:
            v = np.zeros(12)
            for i in ints:
                v[(root + i) % 12] = 1.0
            v[root] += 0.4
            T.append((root, q, ints, v / np.linalg.norm(v), bias))
    return T


TEMPLATES = _templates()


def beat_accents(y, beat_times):
    """每一拍的重音：拍點後 0.12 秒內的音量 + 低頻（貝斯、大鼓）能量"""
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    freqs = librosa.fft_frequencies(sr=SR, n_fft=2048)
    full = S.sum(0)
    low = S[freqs < 180].sum(0)
    fr = librosa.time_to_frames(beat_times, sr=SR, hop_length=HOP)
    w = max(2, int(0.12 * SR / HOP))
    a1 = np.array([full[max(0, f - 1): f + w].max() if f < len(full) else 0 for f in fr])
    a2 = np.array([low[max(0, f - 1): f + w].max() if f < len(low) else 0 for f in fr])
    a1 = a1 / (a1.mean() + 1e-9)
    a2 = a2 / (a2.mean() + 1e-9)
    return a1 + a2


def detect_meter(y, beat_times, bass_onsets=None):
    """回傳 (每小節幾拍, 第幾拍是強拍 phase)"""
    if len(beat_times) < 16:
        return 4, 0
    acc = beat_accents(y, beat_times)
    if bass_onsets is not None and len(bass_onsets):
        # 貝斯常在強拍進來：加進去當參考
        b = np.zeros(len(beat_times))
        for t in bass_onsets:
            i = int(np.argmin(np.abs(beat_times - t)))
            if abs(beat_times[i] - t) < 0.12:
                b[i] += 1
        acc = acc + b / (b.mean() + 1e-9) * 0.7
    best = {}
    for m in (3, 4):
        scores = [acc[ph::m].mean() / (acc.mean() + 1e-9) for ph in range(m)]
        ph = int(np.argmax(scores))
        best[m] = (scores[ph], ph)
    if best[3][0] > best[4][0] * 1.12:
        return 3, best[3][1]
    return 4, best[4][1]


def chord_name(root, q, bass=None, flats=True):
    names = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"] if flats else \
            ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    s = names[root] + q
    if bass is not None and bass != root:
        s += "/" + names[bass]
    return s


def detect_chords(y, unit_time, bar_units, n_bars, bass_notes=None):
    """每小節（必要時半小節）一個和弦。回傳 [{"a": 格, "root", "q", "bass"}]"""
    chroma = librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=HOP)
    times = librosa.frames_to_time(np.arange(chroma.shape[1]), sr=SR, hop_length=HOP)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    loud = np.percentile(rms, 90) + 1e-9

    def best_of(t0, t1):
        m = (times >= t0) & (times < t1)
        if m.sum() < 3 or rms[m[: len(rms)]].mean() < loud * 0.08:
            return None
        c = chroma[:, m].mean(axis=1)
        c = c / (np.linalg.norm(c) + 1e-9)
        sc = [(float(c @ t[3]) * t[4], t) for t in TEMPLATES]
        sc.sort(key=lambda x: -x[0])
        return sc[0]

    out = []
    prev = None
    half = bar_units // 2
    for b in range(n_bars):
        a0 = b * bar_units
        t0, t1, tm = unit_time(a0), unit_time(a0 + bar_units), unit_time(a0 + half)
        whole = best_of(t0, t1)
        if whole is None:
            prev = None
            continue
        segs = [(a0, whole)]
        h1, h2 = best_of(t0, tm), best_of(tm, t1)
        if h1 and h2 and (h1[1][0], h1[1][1]) != (h2[1][0], h2[1][1]) and h1[0] > 0.85 and h2[0] > 0.85 \
                and (h1[0] + h2[0]) / 2 > whole[0] + 0.04:
            segs = [(a0, h1), (a0 + half, h2)]
        for a, (score, (root, q, ints, _, _)) in segs:
            bass = None
            if bass_notes:
                w = np.zeros(12)
                for s, l, p in bass_notes:
                    ov = min(s + l, a + (bar_units if len(segs) == 1 else half)) - max(s, a)
                    if ov > 0:
                        w[p % 12] += ov
                if w.sum() > 0:
                    bp = int(np.argmax(w))
                    if bp != root and any((root + i) % 12 == bp for i in ints):
                        bass = bp
            key = (root, q, bass)
            if key == prev and a == a0:  # 跟上一小節一樣也標（讀譜比較清楚），但半小節重複就不標
                pass
            elif key == prev:
                continue
            out.append({"a": int(a), "root": int(root), "q": q, "bass": bass, "c": round(score, 2)})
            prev = key
    return out


def detect_sections(y, unit_time, bar_units, n_bars, lead_span=None):
    """找段落（看音色、音量的變化）：前奏 / A段 / B段 ... / 尾奏。回傳 [{"a": 格, "label"}]"""
    if n_bars < 12:
        return []
    mfcc = librosa.feature.mfcc(y=y, sr=SR, n_mfcc=20, hop_length=HOP)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    chroma = librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=HOP)
    times = librosa.frames_to_time(np.arange(mfcc.shape[1]), sr=SR, hop_length=HOP)
    F, C = [], []
    for b in range(n_bars):
        t0, t1 = unit_time(b * bar_units), unit_time((b + 1) * bar_units)
        m = (times >= t0) & (times < t1)
        if not m.any():
            m = np.argmin(np.abs(times - t0)) == np.arange(len(times))
        F.append(np.concatenate([mfcc[1:, m].mean(1), [20 * np.log10(rms[m[: len(rms)]].mean() + 1e-6)]]))
        c = chroma[:, m].mean(1)
        C.append(c / (np.linalg.norm(c) + 1e-9))
    F = np.array(F)
    F = (F - F.mean(0)) / (F.std(0) + 1e-9)
    C = np.array(C)
    D = np.linalg.norm(F[:, None] - F[None], axis=2)
    k = 4
    nov = np.zeros(n_bars)
    for i in range(k, n_bars - k + 1):
        nov[i] = D[i - k:i, i:i + k].mean() - 0.5 * (D[i - k:i, i - k:i].mean() + D[i:i + k, i:i + k].mean())
    top = nov.max()
    bounds = []
    if top > 0.3:
        for i in sorted(range(n_bars), key=lambda i: -nov[i]):
            if nov[i] < 0.6 * top:
                break
            if all(abs(i - b) >= 4 for b in bounds):
                bounds.append(i)
    bounds = [0] + sorted(bounds) + [n_bars]
    labels, protos = [], []
    for s0, e0 in zip(bounds[:-1], bounds[1:]):
        f, c = F[s0:e0].mean(0), C[s0:e0].mean(0)
        c = c / (np.linalg.norm(c) + 1e-9)
        hit = None
        for j, (pf, pc) in enumerate(protos):
            if np.linalg.norm(f - pf) < 1.2 and float(c @ pc) > 0.9:
                hit = j
                break
        if hit is None:
            protos.append((f, c))
            hit = len(protos) - 1
        labels.append(hit)
    out = [{"a": int(s0 * bar_units), "label": chr(ord("A") + min(h, 25)) + "段"}
           for s0, h in zip(bounds[:-1], labels)]
    if lead_span and len(out) > 1:
        first, last = lead_span
        if out[1]["a"] <= first:
            out[0]["label"] = "前奏"
        if len(out) > 2 and out[-1]["a"] >= last:
            out[-1]["label"] = "尾奏"
    # 字母照出現順序重新排
    mp = {}
    for o in out:
        if o["label"].endswith("段"):
            L = o["label"][0]
            if L not in mp:
                mp[L] = chr(ord("A") + len(mp))
            o["label"] = mp[L] + "段"
    return out
