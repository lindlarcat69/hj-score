"""
HJ 扒譜 核心
音檔 -> AI 分樂器(demucs) -> 每軌 AI 轉音符(basic-pitch) -> 總譜 + 分譜 (MusicXML / MIDI / HTML / PDF)
"""
import os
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


def melody_pyin(wav_path, low="E3", high="C7"):
    """主旋律追蹤：抓最突出的那條單音線（獨奏通常最大聲、最前面）"""
    from scipy.signal import butter, sosfilt
    hop = 256
    y, sr = librosa.load(wav_path, sr=SR_TRANS, mono=True)
    fmin = librosa.note_to_hz(low)
    y = sosfilt(butter(4, fmin * 0.9, "highpass", fs=sr, output="sos"), y)
    f0, voiced, prob = librosa.pyin(y, fmin=fmin, fmax=librosa.note_to_hz(high), sr=sr,
                                    hop_length=hop, frame_length=2048)
    n = len(f0)
    midi = np.where(voiced, librosa.hz_to_midi(np.nan_to_num(f0, nan=1.0)), np.nan)
    e = librosa.feature.rms(y=y, hop_length=hop)[0][:n]
    midi[e < np.max(e) * 0.03] = np.nan
    r = np.round(midi)
    sm = r.copy()
    for i in range(n):
        w = r[max(0, i - 2): i + 3]
        w = w[~np.isnan(w)]
        sm[i] = np.median(w) if len(w) >= 3 and not np.isnan(r[i]) else r[i]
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
                notes.append((float(t0), float(t1), int(cur), amp))
            cur, st = (None, i) if np.isnan(v) else (v, i)
    # 很短的縫補起來
    out = []
    for nt in notes:
        if out and nt[0] - out[-1][1] < 0.05:
            out[-1] = (out[-1][0], nt[0], out[-1][2], out[-1][3])
        out.append(nt)
    return out


def octave_fix(mel, bp_events):
    """主旋律追蹤偶爾差一個八度：拿 basic-pitch 的結果對照。
    看哪個八度有「跟這個音同時起音、而且夠大聲」的音（伴奏長音不算）"""
    out = []
    for s0, e0, p, a in mel:
        dur = e0 - s0

        def support(q):
            best = 0.0
            for s1, e1, p1, a1 in bp_events:
                if p1 != q:
                    continue
                ov = min(e0, e1) - max(s0, s1)
                if ov < 0.4 * dur:
                    continue
                sync = 1.0 if abs(s1 - s0) < 0.1 else 0.35
                best = max(best, a1 * sync)
            return best
        cands = {q: support(q) for q in (p, p + 12, p - 12)}
        best = max(cands, key=cands.get)
        if best != p and cands[best] > 1.2 * cands[p] + 1e-6:
            p = best
        out.append((s0, e0, p, a))
    return out


def drop_quiet(mel, ratio=0.4):
    """獨奏休息時，追蹤器會去抓伴奏：太小聲的音丟掉"""
    if len(mel) < 4:
        return mel
    med = float(np.median([m[3] for m in mel]))
    return [m for m in mel if m[3] >= med * ratio]


def lead_from(wav, low):
    mel = melody_pyin(wav, low=low)
    if len(mel) < 8:
        return mel
    bp = transcribe(wav)
    return drop_quiet(octave_fix(mel, bp))


# ---------------------------------------------------------------- 整理
def skyline(events, highest=True):
    ev = sorted(events, key=lambda e: (e[0], -e[2] if highest else e[2]))
    out = []
    for s, e, p, a in ev:
        if out and s < out[-1][1] - 0.03:
            ps, pe, pp, pa = out[-1]
            better = (p > pp) if highest else (p < pp)
            if s - ps < 0.06:
                if better:
                    out[-1] = (ps, max(e, pe), p, a)
                continue
            if better or a > pa * 1.5:
                out[-1] = (ps, s, pp, pa)
                out.append((s, e, p, a))
            continue
        out.append((s, e, p, a))
    return [n for n in out if n[1] - n[0] > 0.04]


HARMONICS = (12, 19, 24, 28, 31, 34, 36)


def drop_harmonics(events):
    """去掉泛音假音：同時有一個低八度/十二度…而且比較大聲的音，就是泛音"""
    ev = sorted(events)
    keep = []
    for i, (s, e, p, a) in enumerate(ev):
        fake = False
        for s2, e2, p2, a2 in ev[max(0, i - 40): i + 40]:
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
    for s, e, p, a in sorted(ev):
        if out:
            ps, pe, pp, pa = out[-1]
            gap = s - pe
            if p == pp and gap < 0.12:
                out[-1] = (ps, max(e, pe), pp, max(a, pa)); continue
            if e - s < 0.12 and abs(p - pp) <= 1 and gap < 0.08:
                out[-1] = (ps, max(e, pe), pp, pa); continue
            if key_pcs is not None and p % 12 not in key_pcs and e - s < 0.1 and a < pa:
                continue
        out.append((s, e, p, a))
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
    for st, e, p, a in sorted(events, key=lambda x: -x[3])[:3000]:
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
    for s, e, p, a in events:
        a_ = int(round((grid.pos(s) - shift_beats) * g))
        b_ = max(a_ + 1, int(round((grid.pos(e) - shift_beats) * g)))
        if a_ < 0:
            continue
        groups.setdefault(a_, []).append((p, b_, a))
    on = sorted(groups)
    seq = []
    for i, a_ in enumerate(on):
        gg = sorted(groups[a_], key=lambda x: -x[2])[: (1 if mono else max_poly)]
        end = max(x[1] for x in gg)
        nxt = on[i + 1] if i + 1 < len(on) else end
        end = min(end, nxt)
        if 0 < nxt - end <= 1:
            end = nxt
        seq.append((a_, end - a_, sorted({x[0] for x in gg})))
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
    for a_, l, ps in seq:
        ps = [m + written for m in ps]
        if sp:
            pts = [sp(m) for m in ps]
            el = note.Note(pts[0]) if len(pts) == 1 else chord.Chord(pts)
        else:
            el = note.Note(ps[0]) if len(ps) == 1 else chord.Chord(ps)
        el.quarterLength = l * q
        part.insert(a_ * q, el)
        end = max(end, a_ + l)
    if end < total:
        part.insert(end * q, note.Rest(quarterLength=(total - end) * q))


def _pick_clef(seq, kind):
    if kind == "bass":
        return clef.BassClef()
    if seq:
        med = np.median([np.mean(c) for _, _, c in seq])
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
        rh = [(a, l, [m for m in c if m >= 60]) for a, l, c in seq]
        lh = [(a, l, [m for m in c if m < 60]) for a, l, c in seq]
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
        for a_, l, ps in seq:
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
        separate_on=True, log=log_default, pdf=True, emit=_noop, title=None):
    title = safe_name(title or os.path.splitext(os.path.basename(audio))[0])
    outdir = Path(outdir or Path(audio).resolve().parent / f"{title}_譜")
    outdir.mkdir(parents=True, exist_ok=True)
    stemdir = outdir / "分軌音檔"
    partdir = outdir / "分譜"
    partdir.mkdir(exist_ok=True)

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
                    send_notes(pid, ev)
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
                send_notes("lead", ev)
    else:
        tmp = outdir / "_mix.wav"
        sf.write(tmp, mix.T, 44100)
        log("▶ 轉譜（不分軌，只抓主旋律）...")
        emit("stage", {"stage": "transcribe"})
        emit("part", {"part": "lead", "name": PART_DEFS["lead"]["name"]})
        events["lead"] = lead_from(str(tmp), "C3")
        tmp.unlink()
        send_notes("lead", events["lead"])

    if not events:
        raise RuntimeError("沒有抓到任何音")
    all_ev = [e for v in events.values() for e in v]
    key_pc, kmode = estimate_key(all_ev)
    pcs = scale_pcs(key_pc, kmode)
    for pid in ("lead", "bass"):
        if pid in events:
            events[pid] = clean_mono(events[pid], pcs)

    # 拍子
    emit("stage", {"stage": "beat"})
    first_t = min(e[0] for e in all_ev)
    if bpm:
        bg = BeatGrid(None, bpm_fixed=bpm, origin=first_t)
        shift = 0.0
    else:
        src = drums_y if drums_y is not None else mono
        bt = beat_track(src, SR_TRANS)
        try:
            bg = BeatGrid(bt)
        except ValueError:
            bg = BeatGrid(None, bpm_fixed=90, origin=first_t)
        shift = float(np.floor(bg.pos(first_t) + 0.25))  # 從第一個音所在的拍開始
    log(f"  調：{NOTE_NAMES[key_pc]} {'大調' if kmode == 'major' else '小調'}　速度約 {bg.bpm:.0f}　{beats}/4"
        + ("　（跟著實際拍子對齊，自由速度也 OK）" if not bpm else ""))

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
    total = max(a + l for _, seq in spec for a, l, _ in seq)
    total = ((total + bar - 1) // bar) * bar

    emit("beats", {"bpm": round(bg.bpm), "key": NOTE_NAMES[key_pc] + ("" if kmode == "major" else "m")})
    emit("stage", {"stage": "write"})
    log("▶ 排版總譜和分譜...")
    files = {}
    all_parts = []
    for i, (pid, seq) in enumerate(spec):
        all_parts += make_parts(pid, seq, grid, beats, key_pc, kmode, bg.bpm, total, first=(i == 0))
    score = notate(all_parts, title, "總譜 Full Score")
    xml_full = outdir / f"{title}_總譜.musicxml"
    score.write("musicxml", fp=str(xml_full))
    files["總譜"] = xml_full
    render_list = [("總譜", xml_full)]
    try:
        labels = []
        for pid, _ in spec:
            if PART_DEFS[pid]["kind"] == "piano":
                labels += [PART_DEFS[pid]["name"] + " 右手", PART_DEFS[pid]["name"] + " 左手"]
            else:
                labels.append(PART_DEFS[pid]["name"])
        emit("score", render_live(xml_full, labels, title))
    except Exception as e:
        log(f"  （即時寫譜畫面失敗：{e}）")
    for pid, seq in spec:
        nm = PART_DEFS[pid]["name"]
        ps = make_parts(pid, seq, grid, beats, key_pc, kmode, bg.bpm, total, first=True)
        sc = notate(ps, title, f"分譜：{nm}")
        safe = nm.replace("♭", "b").replace("（", "_").replace("）", "").replace(" ", "_")
        xp = partdir / f"{title}_{safe}.musicxml"
        sc.write("musicxml", fp=str(xp))
        files[f"分譜 {nm}"] = xp
        render_list.append((nm, xp))
    mid = outdir / f"{title}_實際音高.mid"
    try:
        concert_midi(spec, grid, beats, bg.bpm, str(mid))
        files["MIDI"] = mid
    except Exception as e:
        log(f"  MIDI 失敗：{e}")

    log("▶ 產生樂譜預覽（網頁）...")
    html = outdir / f"{title}_樂譜.html"
    try:
        n = render_html(render_list, html, title)
        files["樂譜預覽"] = html
        log(f"  共 {n} 頁")
        if pdf:
            log("▶ 轉 PDF...")
            if html_to_pdf(html, outdir / f"{title}_樂譜.pdf"):
                files["PDF"] = outdir / f"{title}_樂譜.pdf"
            else:
                log("  （PDF 沒轉成，打開網頁版按 Ctrl+P 也能存 PDF）")
    except Exception as e:
        log(f"  預覽失敗：{e}")

    emit("stage", {"stage": "done"})
    log("\n✅ 完成！")
    for k, v in files.items():
        log(f"  {k}：{v}")
    res = {k: str(v) for k, v in files.items()}
    emit("done", {"outdir": str(outdir), "files": res})
    return str(outdir), res
