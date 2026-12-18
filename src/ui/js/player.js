// 播放器：原曲 / 分軌（可以各自調音量、靜音），變速不變調，A-B 循環，聽譜的音（合成器）

export class TimeMap {
  constructor(proj) {
    this.g = proj.grid || 2;
    this.bt = (proj.beat_times && proj.beat_times.length > 2) ? proj.beat_times : null;
    this.spb = 60 / (proj.bpm || 90);
  }
  beatToTime(b) {
    const bt = this.bt;
    if (!bt) return b * this.spb;
    if (b <= 0) return bt[0] + b * (bt[1] - bt[0]);
    const n = bt.length - 1;
    if (b >= n) return bt[n] + (b - n) * (bt[n] - bt[n - 1]);
    const i = Math.floor(b);
    return bt[i] + (b - i) * (bt[i + 1] - bt[i]);
  }
  timeToBeat(t) {
    const bt = this.bt;
    if (!bt) return t / this.spb;
    if (t <= bt[0]) return (t - bt[0]) / (bt[1] - bt[0]);
    const n = bt.length - 1;
    if (t >= bt[n]) return n + (t - bt[n]) / (bt[n] - bt[n - 1]);
    let lo = 0, hi = n;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (bt[m] <= t) lo = m; else hi = m; }
    return lo + (t - bt[lo]) / (bt[lo + 1] - bt[lo]);
  }
  unitToTime(u) { return this.beatToTime(u / this.g); }
  timeToUnit(t) { return this.timeToBeat(t) * this.g; }
}

const STEM_NAMES = { vocals: "主旋律/獨奏", other: "管樂/其他", guitar: "吉他", piano: "鋼琴", bass: "貝斯", drums: "鼓" };

export class Player {
  constructor(proj, pid, onTick) {
    this.proj = proj; this.pid = pid; this.onTick = onTick;
    this.map = new TimeMap(proj);
    this.rate = 1; this.loop = null; this.mode = "mix"; this.synthOn = !proj.audio || !proj.audio.mix;
    this.synthParts = null; this.playing = false;
    this.els = {};
    const a = proj.audio || {};
    const mk = f => { const el = new Audio(`/media?id=${encodeURIComponent(pid)}&f=${encodeURIComponent(f)}`); el.preload = "auto"; el.preservesPitch = true; return el; };
    if (a.mix) this.els.mix = mk(a.mix);
    this.stems = Object.keys(a).filter(k => k !== "mix").map(k => ({ key: k, name: STEM_NAMES[k] || k, vol: 1, mute: false }));
    for (const s of this.stems) this.els[s.key] = mk(a[s.key]);
    this.hasAudio = !!a.mix;
    this.synthTime = 0; this.synthStart = null;
    this._raf = null; this._syncT = 0;
    this.ac = null; this.scheduled = 0; this.voices = [];
  }
  get dur() {
    if (this.els.mix && isFinite(this.els.mix.duration) && this.els.mix.duration > 0) return this.els.mix.duration;
    if (this.proj.dur) return this.proj.dur;
    const last = Math.max(0, ...this.proj.parts.flatMap(p => p.notes.map(n => n.a + n.l)), this.proj.minUnits || 0);
    return this.map.unitToTime(last) + 1;
  }
  activeEls() {
    if (!this.hasAudio) return [];
    if (this.mode === "mix") return [this.els.mix];
    return this.stems.map(s => this.els[s.key]);
  }
  master() { return this.activeEls()[0] || null; }
  get time() {
    const m = this.master();
    if (m) return m.currentTime;
    if (this.playing && this.synthStart != null) return this.synthTime + (this.ac.currentTime - this.synthStart) * this.rate;
    return this.synthTime;
  }
  applyVolumes() {
    for (const k in this.els) this.els[k].volume = 0;
    if (!this.hasAudio) return;
    if (this.mode === "mix") this.els.mix.volume = this.mixVol ?? 1;
    else {
      const solo = this.stems.some(s => s.solo);
      for (const s of this.stems) this.els[s.key].volume = (s.mute || (solo && !s.solo)) ? 0 : s.vol;
    }
  }
  setMode(m) {
    const t = this.time, was = this.playing;
    this.pause();
    this.mode = m;
    this.applyVolumes();
    this.seek(t);
    if (was) this.play();
  }
  setRate(r) {
    this.rate = r;
    for (const k in this.els) { this.els[k].playbackRate = r; this.els[k].preservesPitch = true; }
    if (this.playing && !this.master()) { this.synthTime = this.time; this.synthStart = this.ac.currentTime; }
    this._resetSynth();
  }
  ensureAC() {
    if (!this.ac) this.ac = new (window.AudioContext || window.webkitAudioContext)();
    if (this.ac.state === "suspended") this.ac.resume();
  }
  async play() {
    this.ensureAC();
    this.applyVolumes();
    const t = this.time;
    if (this.loop && (t < this.loop[0] || t >= this.loop[1])) this.seek(this.loop[0]);
    for (const el of this.activeEls()) { el.playbackRate = this.rate; try { await el.play(); } catch (e) {} }
    if (!this.master()) { this.synthStart = this.ac.currentTime; }
    this.playing = true;
    this._resetSynth();
    this._loopTick();
  }
  pause() {
    if (!this.master() && this.playing) this.synthTime = this.time;
    for (const k in this.els) this.els[k].pause();
    this.playing = false;
    this._stopVoices();
    cancelAnimationFrame(this._raf);
    this.onTick && this.onTick(this.time, false);
  }
  toggle() { this.playing ? this.pause() : this.play(); }
  seek(t) {
    t = Math.max(0, Math.min(t, this.dur - 0.05));
    for (const el of this.activeEls()) el.currentTime = t;
    this.synthTime = t; if (this.ac) this.synthStart = this.ac.currentTime;
    this._resetSynth();
    this.onTick && this.onTick(t, this.playing);
  }
  _loopTick() {
    const step = () => {
      if (!this.playing) return;
      const t = this.time;
      if (this.loop && t >= this.loop[1]) this.seek(this.loop[0]);
      else if (t >= this.dur - 0.05 && !this.master()) { this.pause(); this.seek(0); return; }
      // 分軌對時
      if (this.mode === "stems" && performance.now() - this._syncT > 400) {
        this._syncT = performance.now();
        const m = this.master();
        for (const el of this.activeEls().slice(1)) if (Math.abs(el.currentTime - m.currentTime) > 0.04) el.currentTime = m.currentTime;
      }
      const m = this.master();
      if (m && m.ended) { this.pause(); return; }
      this._synthSchedule();
      this.onTick && this.onTick(this.time, true);
      this._raf = requestAnimationFrame(step);
    };
    this._raf = requestAnimationFrame(step);
  }

  // ---------------- 聽譜的音（簡單合成器）
  _resetSynth() { this._stopVoices(); this.scheduled = this.time; }
  _stopVoices() { for (const v of this.voices) { try { v.stop(); } catch (e) {} } this.voices = []; }
  _synthSchedule() {
    if (!this.synthOn || !this.ac) return;
    const now = this.time, ahead = now + 0.6 * this.rate;
    if (this.scheduled >= ahead) return;
    const u0 = this.map.timeToUnit(this.scheduled), u1 = this.map.timeToUnit(ahead);
    const parts = this.proj.parts.filter((p, i) => !this.synthParts || this.synthParts.includes(i));
    for (const p of parts) {
      for (const n of p.notes) {
        if (n.a < u0 || n.a >= u1) continue;
        const ts = this.map.unitToTime(n.a), te = this.map.unitToTime(n.a + n.l);
        const when = this.ac.currentTime + (ts - now) / this.rate;
        const len = Math.max(0.08, (te - ts) / this.rate * 0.95);
        for (const midi of n.p) this._voice(midi, when, len, p.kind);
      }
    }
    this.scheduled = ahead;
  }
  _voice(midi, when, len, kind) {
    const ac = this.ac, o = ac.createOscillator(), g = ac.createGain();
    o.type = kind === "bass" ? "triangle" : (kind === "melody" ? "sawtooth" : "triangle");
    o.frequency.value = 440 * Math.pow(2, (midi - 69) / 12);
    const vol = (kind === "melody" ? 0.09 : 0.05) * (this.synthVol ?? 1);
    const t0 = Math.max(when, ac.currentTime);
    g.gain.setValueAtTime(0, t0);
    g.gain.linearRampToValueAtTime(vol, t0 + 0.015);
    g.gain.setTargetAtTime(vol * 0.6, t0 + 0.05, 0.2);
    g.gain.setTargetAtTime(0, t0 + len, 0.05);
    const f = ac.createBiquadFilter(); f.type = "lowpass"; f.frequency.value = kind === "melody" ? 2600 : 1800;
    o.connect(f); f.connect(g); g.connect(ac.destination);
    o.start(t0); o.stop(t0 + len + 0.3);
    this.voices.push(o);
    if (this.voices.length > 400) this.voices.splice(0, 200);
  }
  destroy() { this.pause(); for (const k in this.els) { this.els[k].src = ""; } if (this.ac) this.ac.close(); }
}
