"""合成測試曲：E♭大調、速度會飄（模擬抒情曲），有獨奏、管樂、鋼琴、貝斯、鼓。回傳 (stems dict, 正解旋律)"""
import numpy as np, soundfile as sf, os
SR = 44100

def tone(f, d, amp, harm, att=0.02):
    t = np.arange(int(d * SR)) / SR
    s = sum(a * np.sin(2 * np.pi * f * k * t) for k, a in harm)
    env = np.minimum(1, t / att) * np.clip(np.minimum(1, (d - t) / 0.05), 0, 1)
    return amp * s * env

def hz(m): return 440 * 2 ** ((m - 69) / 12)

def make(outdir, intro=0.0, acc_bars=0, lead_stem="vocals"):
    """intro：前面幾秒只有觀眾雜音；acc_bars：獨奏進來前只有伴奏幾小節；lead_stem：獨奏放在哪一軌"""
    os.makedirs(outdir, exist_ok=True)
    Eb = 63
    deg = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
    # Misty 風格旋律（不是原曲），(級數, 八度, 拍)
    mel = [(5,0,1),(3,0,1.5),(2,0,.5),(1,0,1), (7,-1,.5),(1,0,.5),(2,0,1),(3,0,2),
           (5,0,1),(6,0,1),(5,0,.5),(3,0,.5),(2,0,1), (1,0,3),(0,0,1),
           (3,0,.5),(4,0,.5),(5,0,1),(1,1,1),(7,0,1), (6,0,2),(5,0,2)]
    chords = [[63,67,70],[60,63,67],[65,68,72],[58,62,65,68],[63,67,70],[56,60,63],[58,62,65],[63,67,70]]
    roots = [39,36,41,34,39,44,34,39]
    lead_off = 4 * acc_bars
    nbeats = sum(b for *_, b in mel) + lead_off
    # 速度飄：60~72
    bpm_curve = lambda b: 66 + 6 * np.sin(b / 5)
    times = [0.5 + intro]
    for b in range(int(nbeats) + 2):
        times.append(times[-1] + 60 / bpm_curve(b))
    times = np.array(times)
    bt = lambda b: np.interp(b, np.arange(len(times)), times)
    L = int((times[-1] + 1) * SR)
    stems = {k: np.zeros(L) for k in ["vocals", "other", "piano", "bass", "drums", "guitar"]}
    truth = []
    pos = float(lead_off)
    for d, o, b in mel:
        t0, t1 = bt(pos), bt(pos + b)
        if d:
            m = Eb + deg[d] + 12 * o + 12  # 小號在 E♭4~
            truth.append((pos, b, m))
            s = tone(hz(m), (t1 - t0) * 0.92, 0.35, [(1, 1), (2, .7), (3, .5), (4, .3), (5, .15)])
            vib = 1  # 加一點顫音
            i = int(t0 * SR); stems[lead_stem][i:i + len(s)] += s
        pos += b
    for bi in range(int(nbeats // 4)):
        t0, t1 = bt(bi * 4), bt(bi * 4 + 4)
        ch = chords[bi % len(chords)]
        for m in ch:  # 鋼琴：每拍按一次
            for k in range(4):
                a, bb = bt(bi * 4 + k), bt(bi * 4 + k + 1)
                s = tone(hz(m), (bb - a) * 0.8, 0.07, [(1, 1), (2, .4), (3, .1)], att=0.005)
                i = int(a * SR); stems["piano"][i:i + len(s)] += s
        for m in ch[:3]:  # 管樂長音
            s = tone(hz(m - 12 + 12), (t1 - t0) * 0.95, 0.05, [(1, 1), (2, .5), (3, .3)], att=0.1)
            i = int(t0 * SR); stems["other"][i:i + len(s)] += s
        r = roots[bi % len(roots)]
        for k, mm in enumerate([r, r, r + 7, r]):  # 貝斯
            a, bb = bt(bi * 4 + k), bt(bi * 4 + k + 1)
            s = tone(hz(mm), (bb - a) * 0.85, 0.3, [(1, 1), (2, .5), (3, .2)], att=0.01)
            i = int(a * SR); stems["bass"][i:i + len(s)] += s
    rng = np.random.default_rng(1)
    for b in range(int(nbeats)):
        i = int(bt(b) * SR)
        n = int(0.06 * SR)
        hit = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (0.01 * SR)) * (0.5 if b % 2 else 0.25)
        stems["drums"][i:i + n] += hit
    if intro > 0:
        # 觀眾雜音：寬頻噪音 + 拍手 + 講話一樣的低頻嗡嗡聲，分樂器時會漏到每一軌
        n = int((intro + 0.4) * SR)
        crowd = rng.normal(0, 1, n)
        from scipy.signal import lfilter
        crowd = lfilter([1], [1, -0.97], crowd) * 0.004
        for c in range(25):
            i = int(rng.uniform(0, n - 3000)); crowd[i:i + 2000] += rng.normal(0, 1, 2000) * np.exp(-np.arange(2000) / 300) * 0.15
        t = np.arange(n) / SR
        crowd += 0.02 * np.sin(2 * np.pi * (110 + 20 * np.sin(t * 3)) * t) * (rng.random(n) > 0.0)
        for k, frac in [("other", 0.5), ("piano", 0.3), ("bass", 0.4), ("vocals", 0.5), ("guitar", 0.3), ("drums", 0.6)]:
            stems[k][:n] += crowd * frac
    paths = {}
    for k, v in stems.items():
        p = os.path.join(outdir, k + ".wav"); sf.write(p, np.stack([v, v]).T * 0.8, SR); paths[k] = p
    mix = sum(stems.values())
    sf.write(os.path.join(outdir, "mix.wav"), np.stack([mix, mix]).T / np.abs(mix).max() * 0.8, SR)
    return paths, truth
