// 樂譜編輯器：畫譜、選音符、改譜、復原、自動存檔、播放時跟譜亮、寫譜動畫
import { BAND_VOICES, buildMEI, INSTRUMENTS, keyName, chordLabel, parseChord } from "./mei.js";
import { Player } from "./player.js";
import { shapeFor, diagramSVG } from "./chords.js";

let VEROVIO = null;
async function verovio() {
  if (VEROVIO) return VEROVIO;
  const [{ default: createVerovioModule }, { VerovioToolkit }] = await Promise.all([
    import("/ui/lib/verovio-module.mjs"), import("/ui/lib/verovio.mjs")]);
  const M = await createVerovioModule();
  VEROVIO = { M, VerovioToolkit };
  return VEROVIO;
}
export async function newToolkit() {
  const v = await verovio();
  return new v.VerovioToolkit(v.M);
}

const $ = (s, r = document) => r.querySelector(s);
const clone = o => JSON.parse(JSON.stringify(o));
const PART_COLORS = { melody: "--lead", poly: "--other", piano: "--piano", bass: "--bass" };
const STEM_OF = { lead: ["vocals", "other"], other: ["other"], guitar: ["guitar"], piano: ["piano"], bass: ["bass"] };

export class Editor {
  constructor(root, ui) {
    this.root = root; this.ui = ui;       // ui: {toast, status}
    this.proj = null; this.pid = null; this.tk = null; this.map = {};
    this.sel = null; this.undo = []; this.redo = [];
    this.zoom = 40; this.player = null; this.follow = true;
    this.view = "score"; this.byNote = {}; this.lastPlaying = [];
    this.saveTimer = null; this.dirty = false;
    this.dur = 4; this.dot = false;
    this._bind();
  }

  // ------------------------------------------------------------ 開專案
  async open(pid, { animate = false } = {}) {
    if (this.player) { this.player.destroy(); this.player = null; }
    const r = await fetch(`/api/project?id=${encodeURIComponent(pid)}`);
    const proj = await r.json();
    if (proj.error) { this.ui.toast(proj.error); return; }
    this.pid = pid; this.proj = proj; this.sel = null; this.undo = []; this.redo = [];
    if (!proj.view) proj.view = { parts: proj.parts.map((p, i) => ({ idx: i, inst: p.inst || "c", visible: true })), showChords: true, showConf: true };
    // 舊資料補齊
    proj.view.parts = proj.parts.map((p, i) => proj.view.parts.find(x => x.idx === i) || { idx: i, inst: p.inst || "c", visible: true });
    this.tk = this.tk || await newToolkit();
    this.player = new Player(proj, pid, (t, playing) => this._onTick(t, playing));
    this.wave = []; this.contour = null; this._cvLoading = false;
    if (proj.ensemble === "band" && !proj.bandApplied) { proj.bandApplied = true; setTimeout(() => { if (this.pid === pid) { this.toBand(true); } }, 0); }
    fetch(`/api/wave?id=${encodeURIComponent(pid)}`).then(r => r.json()).then(w => { if (this.pid === pid) { this.wave = w.env || []; this._drawWave(this.player ? this.player.time : 0); } }).catch(() => {});
    this._setupHeader();
    this._buildPartsPanel();
    this._buildMixer();
    this.render();
    this._renderChordStrip();
    $("#edTitle").textContent = proj.title;
    $("#revertBtn").style.display = proj.audio && proj.audio.mix ? "" : "none";
    this._onTick(0, false);
    const m = this.player.els.mix;
    if (m) m.addEventListener("loadedmetadata", () => this._onTick(this.player.time, this.player.playing), { once: true });
    if (animate) this.animateWrite();
  }

  // ------------------------------------------------------------ 畫譜
  meiOpts(extra = {}) {
    const v = this.proj.view;
    return { parts: v.parts, transpose: this.proj.transpose || 0, showChords: v.showChords, showLyrics: v.showLyrics !== false,
             confLow: v.showConf ? 0.45 : -1, ...extra };
  }
  render(keepScroll = true) {
    const paper = $("#edPaper"), box = $("#edScore");
    const st = paper.scrollTop;
    if (this.view === "chart") { this._renderChart(); return; }
    if (this.view === "curve") { this._renderCurve(); return; }
    const t0 = performance.now();
    const { mei, map, staves } = buildMEI(this.proj, this.meiOpts());
    this.staves = staves;
    this.map = map;
    const w = Math.max(600, box.clientWidth - 10);
    this.tk.setOptions({ pageWidth: Math.round(w * 100 / this.zoom), pageHeight: 60000, adjustPageHeight: true,
      scale: this.zoom, breaks: "auto", header: "none", footer: "none", systemDivider: "none",
      pageMarginLeft: 60, pageMarginRight: 30, pageMarginTop: 30,
      spacingSystem: 14, lyricTopMinMargin: 1 });
    this.tk.loadData(mei);
    box.innerHTML = this.tk.renderToSVG(1);
    // 音符 id -> 畫面元素
    this.byNote = {};
    for (const [eid, info] of Object.entries(map)) {
      if (info.note) (this.byNote[info.part + ":" + info.note] ||= []).push(eid);
    }
    this._paintSel();
    if (keepScroll) paper.scrollTop = st;
    this._buildPlayhead();
    if (this.player) this._onTick(this.player.time, this.player.playing, true);
    this.ui.debug && console.log("render ms", performance.now() - t0);
  }

  // 播放線：每個小節記下「第幾格 -> 畫面 x」，播放時內插
  _buildPlayhead() {
    const paper = $("#edPaper");
    let ph = $("#playhead"), hi = $("#barHi");
    if (!ph) {
      hi = document.createElement("div"); hi.id = "barHi"; paper.appendChild(hi);
      ph = document.createElement("div"); ph.id = "playhead"; paper.appendChild(ph);
    }
    this.mLay = [];
    if (this.view !== "score") { ph.style.display = hi.style.display = "none"; return; }
    const pr = paper.getBoundingClientRect(), ox = paper.scrollLeft - pr.left, oy = paper.scrollTop - pr.top;
    const bar = this.proj.beats * this.proj.grid;
    const pts = {};
    for (const [eid, info] of Object.entries(this.map || {})) {
      const u = info.unit ?? info.a;
      if (u == null || info.chord != null) continue;
      const el = document.getElementById(eid); if (!el) continue;
      const head = el.querySelector(".notehead") || el;
      const r = head.getBoundingClientRect(); if (!r.width) continue;
      const m = Math.floor(u / bar);
      ((pts[m] ||= {})[u] ||= []).push(r.left + ox + (info.rest ? r.width / 2 : 0));
    }
    document.querySelectorAll("#edScore g.measure").forEach(g => {
      const m = parseInt((g.id || "").slice(1)) - 1; if (isNaN(m)) return;
      let L = 1e9, R = -1e9, T = 1e9, B = -1e9;
      g.querySelectorAll(":scope > g.staff").forEach(sf => {
        const lines = sf.querySelectorAll(":scope > path");
        (lines.length ? lines : [sf]).forEach(ln => {
          const r = ln.getBoundingClientRect();
          L = Math.min(L, r.left); R = Math.max(R, r.right); T = Math.min(T, r.top); B = Math.max(B, r.bottom);
        });
      });
      if (R < L) return;
      const a = Object.entries(pts[m] || {}).map(([u, xs]) => [+u, Math.min(...xs)]).sort((x, y) => x[0] - y[0]);
      const m0 = m * bar;
      if (!a.length || a[0][0] > m0) a.unshift([m0, (a.length ? Math.min(a[0][1], L + ox + 12) : L + ox + 12)]);
      a.push([m0 + bar, R + ox - 4]);
      this.mLay[m] = { a, L: L + ox, R: R + ox, T: T + oy - 14, B: B + oy + 14 };
    });
  }
  _placePlayhead(u, show, playing) {
    const ph = $("#playhead"), hi = $("#barHi");
    if (!ph) return;
    if (this.view !== "score") { ph.style.display = hi.style.display = "none"; return; }
    const bar = this.proj.beats * this.proj.grid;
    const m = Math.floor(u / bar), lay = this.mLay && this.mLay[m];
    if (!show || !lay) { ph.style.display = hi.style.display = "none"; return; }
    const a = lay.a; let x = a[a.length - 1][1];
    for (let i = 0; i + 1 < a.length; i++) if (u < a[i + 1][0]) {
      const f = (u - a[i][0]) / (a[i + 1][0] - a[i][0] || 1);
      x = a[i][1] + Math.max(0, Math.min(1, f)) * (a[i + 1][1] - a[i][1]); break;
    }
    Object.assign(ph.style, { display: "block", left: x - 1.5 + "px", top: lay.T + "px", height: lay.B - lay.T + "px" });
    Object.assign(hi.style, { display: "block", left: lay.L + "px", top: lay.T + "px", width: lay.R - lay.L + "px", height: lay.B - lay.T + "px" });
    if (this.follow && playing && this._phSys !== lay.T) {
      this._phSys = lay.T;
      const paper = $("#edPaper"), top = paper.scrollTop, h = paper.clientHeight;
      if (lay.T < top + 4 || lay.B > top + h - 4) paper.scrollTo({ top: Math.max(0, lay.T - h * 0.18), behavior: "smooth" });
    }
  }

  // 進度條＝整首歌的波形，播過的地方變色
  _drawWave(t) {
    const cv = $("#waveCv"); if (!cv) return;
    const w = cv.clientWidth, h = cv.clientHeight; if (!w) return;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const env = this.wave || [], dur = this.player ? this.player.dur : 0;
    const px = dur ? t / dur * w : 0;
    const lp = this.player && this.player.loop;
    if (lp && dur) { g.fillStyle = "rgba(255,212,59,.18)"; g.fillRect(lp[0] / dur * w, 0, (lp[1] - lp[0]) / dur * w, h); }
    if (env.length) {
      const n = Math.max(1, Math.floor(w / 2));
      for (let i = 0; i < n; i++) {
        const a = Math.floor(i / n * env.length), b = Math.max(a + 1, Math.floor((i + 1) / n * env.length));
        let m = 0; for (let k = a; k < b; k++) m = Math.max(m, env[k]);
        const bh = Math.max(1, m * (h - 6));
        g.fillStyle = i * 2 < px ? "#f59f00" : "rgba(255,255,255,.28)";
        g.fillRect(i * 2, (h - bh) / 2, 1.4, bh);
      }
    }
    g.fillStyle = "#f03e3e"; g.fillRect(px - 1, 0, 2, h);
  }
  // 譜上的位置（畫面座標）→ 第幾格
  _unitAt(clientX, clientY, sameRowAs) {
    const paper = $("#edPaper"), pr = paper.getBoundingClientRect();
    const x = clientX - pr.left + paper.scrollLeft, y = clientY - pr.top + paper.scrollTop;
    const bar = this.proj.beats * this.proj.grid;
    let best = null, bd = 1e9;
    (this.mLay || []).forEach((lay, m) => {
      if (!lay) return;
      if (sameRowAs != null && lay.T !== sameRowAs) return;
      const dy = y < lay.T ? lay.T - y : y > lay.B ? y - lay.B : 0;
      const dx = x < lay.L ? lay.L - x : x > lay.R ? x - lay.R : 0;
      const d = dy * 4 + dx;
      if (d < bd) { bd = d; best = [m, lay]; }
    });
    if (!best || (sameRowAs == null && bd > 60)) return null;
    const [m, lay] = best, a = lay.a;
    const xx = Math.max(a[0][1], Math.min(a[a.length - 1][1], x));
    for (let i = 0; i + 1 < a.length; i++) if (xx <= a[i + 1][1]) {
      const f = (xx - a[i][1]) / (a[i + 1][1] - a[i][1] || 1);
      return { u: a[i][0] + f * (a[i + 1][0] - a[i][0]), row: lay.T };
    }
    return { u: m * bar + bar, row: lay.T };
  }

  // ------------------------------------------------------------ 音高曲線
  _curvePart() {
    let i = this.proj.parts.findIndex(p => p.id === "lead");
    if (i < 0) i = this.proj.parts.findIndex(p => p.kind === "melody");
    return Math.max(0, i);
  }
  _renderCurve() {
    const paper = $("#edPaper"), box = $("#edScore");
    $("#playhead") && ($("#playhead").style.display = "none"); $("#barHi") && ($("#barHi").style.display = "none");
    this.map = {}; this.byNote = {};
    const dur = Math.max((this.player && this.player.dur) || 0, this.proj.dur || 0, 10);
    this.cvPx = 110 * this.zoom / 40;                  // 每秒幾個像素（Ctrl+滾輪可以縮放）
    const W = Math.max(paper.clientWidth, Math.ceil(dur * this.cvPx) + 80), H = Math.max(320, paper.clientHeight - 8);
    box.innerHTML = `<div class="cvwrap" style="width:${W}px;height:${H}px"><canvas id="pcv"></canvas>${this.contour ? "" : `<span class="cvmsg" id="cvMsg">音高曲線計算中…（第一次打開要等一下）</span>`}</div>`;
    const cv = $("#pcv");
    cv.onclick = e => this._curveClick(e);
    if (!this._cvScroll) { this._cvScroll = () => { if (this.view === "curve") this._drawCurve(); }; paper.addEventListener("scroll", this._cvScroll); }
    if (!this.contour && !this._cvLoading) {
      this._cvLoading = true; const pid = this.pid;
      fetch(`/api/contour?id=${encodeURIComponent(pid)}`).then(r => r.json()).then(c => {
        this._cvLoading = false; if (this.pid !== pid) return;
        this.contour = c; if (this.view === "curve") this._renderCurve();
      }).catch(() => { this._cvLoading = false; });
    }
    this._drawCurve();
  }
  _cvGeom() {
    const pi = this._curvePart(), po = (this.proj.view.parts || []).find(x => x.idx === pi) || {};
    const sh = ((INSTRUMENTS[po.inst] || {}).shift || 0) + (this.proj.transpose || 0);
    const ns = this.proj.parts[pi] ? this.proj.parts[pi].notes : [];
    const c = this.contour, off = c && c.off ? c.off : 0;
    let lo = 200, hi = 0;
    ns.forEach(n => n.p.forEach(m => { lo = Math.min(lo, m + sh); hi = Math.max(hi, m + sh); }));
    if (c && c.m) for (const v of c.m) if (v != null) { const w = v - off + sh; if (w > 30 && w < 110) { lo = Math.min(lo, w); hi = Math.max(hi, w); } }
    if (lo > hi) { lo = 60; hi = 84; }
    lo = Math.floor(lo) - 3; hi = Math.ceil(hi) + 3;
    return { pi, sh, ns, off, lo, hi };
  }
  _drawCurve() {
    const cv = $("#pcv"); if (!cv) return;
    const paper = $("#edPaper"), W = paper.clientWidth, H = cv.parentNode.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.width = W + "px"; cv.style.height = H + "px"; }
    cv.style.left = paper.scrollLeft + "px";
    cv.parentNode.querySelectorAll(".cvmsg").forEach(m => m.style.left = (paper.scrollLeft + 58) + "px");
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const G = this._cvGeom(); this._cvG = G;
    const x0 = paper.scrollLeft, px = this.cvPx, LEFT = 46;
    const rowH = (H - 20) / (G.hi - G.lo + 1);
    const Y = m => 10 + (G.hi - m + 0.5) * rowH;
    const X = t => LEFT + t * px - x0;
    const T0 = (x0 - LEFT) / px, T1 = T0 + W / px;
    g.fillStyle = "#15151c"; g.fillRect(0, 0, W, H);
    const NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
    for (let m = G.lo; m <= G.hi; m++) {
      const black = [1, 3, 6, 8, 10].includes(((m % 12) + 12) % 12);
      g.fillStyle = black ? "#1b1b24" : "#202029"; g.fillRect(0, Y(m) - rowH / 2, W, rowH);
      if (((m % 12) + 12) % 12 === 0) { g.fillStyle = "rgba(255,255,255,.16)"; g.fillRect(0, Y(m) + rowH / 2 - 1, W, 1); }
    }
    // 小節線
    const pl = this.player, bar = this.proj.beats * this.proj.grid;
    if (pl) {
      const nbar = Math.ceil(pl.map.timeToUnit(pl.dur) / bar) + 1;
      g.font = "11px system-ui"; g.textAlign = "left";
      for (let b = 0; b <= nbar; b++) {
        const t = pl.map.unitToTime(b * bar); if (t < T0 - 1 || t > T1 + 1) continue;
        g.fillStyle = "rgba(255,255,255,.22)"; g.fillRect(X(t), 0, 1, H);
        g.fillStyle = "rgba(255,255,255,.45)"; g.fillText(String(b + 1), X(t) + 3, 12);
        for (let k = 1; k < this.proj.beats; k++) { const tb = pl.map.unitToTime(b * bar + k * this.proj.grid); g.fillStyle = "rgba(255,255,255,.07)"; g.fillRect(X(tb), 0, 1, H); }
      }
      // 音符方塊
      this._cvRects = [];
      for (const n of G.ns) {
        const ta = pl.map.unitToTime(n.a), tb = pl.map.unitToTime(n.a + n.l);
        if (tb < T0 || ta > T1) continue;
        for (const m of n.p) {
          const sel = this.sel && this.sel.part === G.pi && (this.sel.note === n.id || (this.sel.range && n.a >= this.sel.range[0] && n.a <= this.sel.range[1]));
          const low = (n.c ?? 1) < 0.45 && this.proj.view.showConf !== false;
          const r = [X(ta) + 1, Y(m + G.sh) - rowH / 2 + 1, Math.max(3, (tb - ta) * px - 2), Math.max(4, rowH - 2)];
          g.fillStyle = sel ? "#4dabf7" : low ? "rgba(214,51,108,.75)" : "rgba(245,159,0,.55)";
          g.beginPath(); g.roundRect(...r, 3); g.fill();
          this._cvRects.push([...r, n.id, m]);
        }
      }
    }
    // 音高曲線
    const c = this.contour;
    if (c && c.m && c.m.length) {
      const fps = c.fps, i0 = Math.max(0, Math.floor(T0 * fps)), i1 = Math.min(c.m.length, Math.ceil(T1 * fps) + 1);
      g.lineWidth = 2; g.strokeStyle = "#e9ecef"; g.lineJoin = "round";
      let on = false; g.beginPath();
      for (let i = i0; i < i1; i++) {
        const v = c.m[i];
        if (v == null) { on = false; continue; }
        const x = X(i / fps), y = Y(v - G.off + G.sh);
        if (!on) { g.moveTo(x, y); on = true; } else g.lineTo(x, y);
      }
      g.stroke();
    }
    // 左邊音名
    g.fillStyle = "#101016"; g.fillRect(0, 0, LEFT - 4, H);
    g.font = "11px system-ui"; g.textAlign = "right";
    for (let m = G.lo; m <= G.hi; m++) {
      const pc = ((m % 12) + 12) % 12;
      if (rowH < 11 && ![0, 4, 7].includes(pc)) continue;
      g.fillStyle = pc === 0 ? "#fff" : "rgba(255,255,255,.5)";
      g.fillText(NAMES[pc] + (Math.floor(m / 12) - 1), LEFT - 8, Y(m) + 4);
    }
    // 播放線
    if (pl) { const x = X(pl.time); if (x > LEFT) { g.fillStyle = "#f03e3e"; g.fillRect(x - 1, 0, 2.5, H); } }
    const msg = $("#cvMsg");
    if (msg && c) msg.remove();
    if (c && !$("#cvInfo")) {
      const s = document.createElement("span"); s.className = "cvmsg"; s.id = "cvInfo";
      s.textContent = `白線＝實際的音高　橘色＝扒出來的音（點一下可以改，↑↓ 換音）` + (Math.abs(c.off || 0) >= 0.08 ? `　整首偏${c.off < 0 ? "低" : "高"} ${Math.abs(c.off).toFixed(2)} 個半音，已對齊` : "");
      cv.parentNode.appendChild(s); s.style.left = (paper.scrollLeft + 58) + "px";
    }
  }
  _curveClick(e) {
    const r = e.target.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    const hit = (this._cvRects || []).find(q => x >= q[0] && x <= q[0] + q[2] && y >= q[1] - 2 && y <= q[1] + q[3] + 2);
    const pl = this.player; if (!pl) return;
    if (hit) {
      const n = this._notes(this._cvG.pi).find(z => z.id === hit[4]);
      this.select({ part: this._cvG.pi, note: hit[4], pitch: n && n.p.length > 1 ? hit[5] : null });
      if (n) pl.seek(pl.map.unitToTime(n.a));
    } else {
      this.select(null);
      pl.seek(Math.max(0, (x + $("#edPaper").scrollLeft - 46) / this.cvPx));
    }
    this._drawCurve();
  }

  _renderChart() {
    const p = this.proj, g = p.grid, bar = p.beats * g, T = p.transpose || 0;
    const last = Math.max(bar, ...p.parts.flatMap(x => x.notes.map(n => n.a + n.l)), p.minUnits || 0);
    const nb = Math.ceil(last / bar);
    let html = `<div class="chart">`;
    const secs = Object.fromEntries((p.sections || []).map(s => [Math.floor(s.a / bar), s.label]));
    for (let b = 0; b < nb; b++) {
      if (secs[b] != null) html += `<div class="csec">【${secs[b]}】</div>`;
      const chs = (p.chords || []).filter(c => c.a >= b * bar && c.a < (b + 1) * bar);
      html += `<div class="cbar" data-bar="${b}"><span class="cnum">${b + 1}</span>${chs.map(c => `<b>${chordLabel(c, T, p)}</b>`).join(" ") || "<i>%</i>"}</div>`;
    }
    $("#edScore").innerHTML = html + `</div>`;
    this.map = {};
  }

  _renderChordStrip() {
    const el = $("#chordStrip");
    if (!this.proj.view.showChords || !(this.proj.chords || []).length) { el.innerHTML = ""; el.style.display = "none"; return; }
    el.style.display = "flex";
    const T = this.proj.transpose || 0, seen = new Map();
    for (const c of this.proj.chords) {
      const lab = chordLabel({ ...c, bass: null }, T, this.proj);
      if (!seen.has(lab)) seen.set(lab, c);
    }
    el.innerHTML = [...seen.entries()].map(([lab, c]) => {
      const sh = shapeFor(((c.root + T) % 12 + 12) % 12, c.q);
      return `<div class="cd" data-a="${c.a}" data-lab="${lab}">${diagramSVG(sh)}<span>${lab}</span></div>`;
    }).join("");
  }

  // ------------------------------------------------------------ 選取
  _hit(target) {
    let n = target;
    while (n && n !== document && n.id !== "edScore") {
      if (n.id && this.map[n.id]) return [n.id, this.map[n.id]];
      n = n.parentNode;
    }
    return null;
  }
  _nearest(x, y) {
    // 沒點準：找 14px 內最近的音符/休止符
    let best = null, bd = 14 * 14;
    for (const [eid, info] of Object.entries(this.map)) {
      if (!info.note && !info.rest) continue;
      const el = document.getElementById(eid); if (!el) continue;
      const head = el.querySelector(".notehead") || el;
      const r = head.getBoundingClientRect();
      const dx = Math.max(r.left - x, 0, x - r.right), dy = Math.max(r.top - y, 0, y - r.bottom);
      const d = dx * dx + dy * dy;
      if (d < bd) { bd = d; best = [eid, info]; }
    }
    return best;
  }
  select(sel) { this.sel = sel; this._paintSel(); this._showEditBar(); }
  _paintSel() {
    if (this.view === "curve") { this._drawCurve(); }
    document.querySelectorAll("#edScore .sel").forEach(e => e.classList.remove("sel"));
    if (!this.sel) return;
    if (this.sel.note != null || this.sel.range) {
      let ids = this.byNote[this.sel.part + ":" + this.sel.note] || [];
      if (this.sel.range) ids = this._rangeNotes().flatMap(n => this.byNote[this.sel.part + ":" + n.id] || []);
      if (this.sel.pitch != null) {
        const one = ids.filter(id => this.map[id] && this.map[id].pitch === this.sel.pitch);
        if (one.length) ids = one;
      }
      ids.forEach(id => { const e = document.getElementById(id); if (e) e.classList.add("sel"); });
    } else if (this.sel.rest) {
      const e = document.getElementById(this.sel.eid); if (e) e.classList.add("sel");
    }
  }
  selNote() {
    if (!this.sel || this.sel.note == null) return null;
    return this.proj.parts[this.sel.part].notes.find(n => n.id === this.sel.note) || null;
  }
  _showEditBar() {
    const bar = $("#editBar");
    const n = this.selNote();
    bar.classList.toggle("on", !!this.sel);
    const info = $("#selInfo");
    if (!this.sel) { info.textContent = "點譜上的音符或休止符就可以改"; return; }
    const part = this.proj.parts[this.sel.part];
    if (this.sel.range) {
      const bar = this.proj.beats * this.proj.grid, ns = this._rangeNotes();
      info.innerHTML = `<b>${part.name}</b>　選了 ${ns.length} 個音（第 ${Math.floor(this.sel.range[0] / bar) + 1}～${Math.floor(this.sel.range[1] / bar) + 1} 小節）　Delete＝全部刪掉，↑↓＝全部移調`;
      return;
    }
    if (n) {
      const k = this._selPitchIdx(n);
      const nm = n.p.map((m, i) => { const t = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"][((m + (this.proj.transpose || 0)) % 12 + 12) % 12] + (Math.floor((m + (this.proj.transpose || 0)) / 12) - 1); return k >= 0 ? (i === k ? `<u>${t}</u>` : `<span style="opacity:.5">${t}</span>`) : t; }).join("+")
        + (k >= 0 ? "　<span class='hint'>只改底線這顆（Shift＋點＝整個和弦）</span>" : (n.p.length > 1 ? "　<span class='hint'>整個和弦（點單一顆音頭可以只改那顆）</span>" : ""));
      info.innerHTML = `<b>${part.name}</b>　${nm}（實際音高）　第 ${Math.floor(n.a / (this.proj.beats * this.proj.grid)) + 1} 小節${(n.c ?? 1) < 0.45 ? '　<span class="lowc">AI 沒把握</span>' : ""}`;
    } else info.innerHTML = `<b>${part.name}</b>　休止符：按 1~7 放音符進去`;
  }

  // ------------------------------------------------------------ 改譜
  snapshot() { this.undo.push(JSON.stringify({ parts: this.proj.parts, chords: this.proj.chords, sections: this.proj.sections, grid: this.proj.grid, minUnits: this.proj.minUnits })); if (this.undo.length > 200) this.undo.shift(); this.redo = []; }
  _restore(s) { const o = JSON.parse(s); Object.assign(this.proj, o); }
  doUndo() { if (!this.undo.length) return; this.redo.push(JSON.stringify({ parts: this.proj.parts, chords: this.proj.chords, sections: this.proj.sections, grid: this.proj.grid, minUnits: this.proj.minUnits })); this._restore(this.undo.pop()); this.changed(); }
  doRedo() { if (!this.redo.length) return; this.undo.push(JSON.stringify({ parts: this.proj.parts, chords: this.proj.chords, sections: this.proj.sections, grid: this.proj.grid, minUnits: this.proj.minUnits })); this._restore(this.redo.pop()); this.changed(); }
  changed(rerender = true) {
    this.dirty = true;
    $("#saveState").textContent = "未存檔…";
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.save(), 900);
    if (rerender) {
      // 連續按鍵時合併成一次重畫（大譜面一次要零點幾秒）
      clearTimeout(this._rt);
      const now = performance.now();
      if (!this._lastR || now - this._lastR > 250) { this._lastR = now; this.render(); this._renderChordStrip(); }
      else this._rt = setTimeout(() => { this._lastR = performance.now(); this.render(); this._renderChordStrip(); }, 160);
    }
    this._showEditBar();
  }
  async save() {
    if (!this.pid) return;
    const r = await fetch("/api/project/save", { method: "POST", body: JSON.stringify({ id: this.pid, project: this.proj }) });
    const d = await r.json();
    $("#saveState").textContent = d.ok ? "已存檔 ✓" : "存檔失敗";
    this.dirty = !d.ok;
  }
  async revertAI() {
    if (!(await uiAsk("確定要還原成 AI 一開始扒出來的結果嗎？\n你改過的地方都會不見（還是可以按「復原」救回來）。"))) return;
    const ai = await (await fetch(`/api/project/ai?id=${encodeURIComponent(this.pid)}`)).json();
    if (!ai.parts) { this.ui.toast("這首沒有 AI 結果可以還原"); return; }
    this.snapshot();
    this.proj.parts = ai.parts; this.proj.chords = ai.chords || []; this.proj.sections = ai.sections || [];
    if (ai.grid) this.proj.grid = ai.grid;
    this.sel = null; this.changed();
  }
  _notes(pi) { return this.proj.parts[pi].notes; }
  _sort(pi) { this._notes(pi).sort((a, b) => a.a - b.a); }
  _newId(pi) { return `${this.proj.parts[pi].id}e${Date.now().toString(36)}${Math.floor(Math.random() * 99)}`; }
  _clearRange(pi, a, b, except) {
    const ns = this._notes(pi);
    for (let i = ns.length - 1; i >= 0; i--) {
      const n = ns[i];
      if (n === except) continue;
      if (n.a >= a && n.a < b) {
        if (n.a + n.l <= b) ns.splice(i, 1);
        else { const cut = b - n.a; n.a = b; n.l -= cut; }
      } else if (n.a < a && n.a + n.l > a) n.l = a - n.a;
    }
  }
  _refineGrid() {
    // 8 分格子 -> 16 分格子
    const p = this.proj;
    if (p.grid >= 4) return;
    const k = 4 / p.grid;
    for (const part of p.parts) for (const n of part.notes) { n.a *= k; n.l *= k; }
    for (const c of p.chords || []) c.a *= k;
    for (const s of p.sections || []) s.a *= k;
    if (p.minUnits) p.minUnits *= k;
    p.grid = 4;
    if (this.sel && this.sel.rest) { this.sel.a *= k; this.sel.l *= k; }
  }
  degreePitch(d, ref) {
    const p = this.proj;
    const tonic = p.mode === "minor" ? (p.key + 3) % 12 : p.key;
    // 首調：1~7 都在「參考音所在的那個八度」裡（以 1 為底），要換八度用 Shift+↑↓
    let base = ref - (((ref - tonic) % 12) + 12) % 12;
    return base + [0, 2, 4, 5, 7, 9, 11][d - 1];
  }
  _refPitch(pi, a) {
    const ns = this._notes(pi).filter(n => n.a <= a).sort((x, y) => y.a - x.a);
    if (ns.length) return ns[0].p[ns[0].p.length - 1];
    const kind = this.proj.parts[pi].kind;
    return kind === "bass" ? 43 : 62;
  }
  setDegree(d) {
    const n = this.selNote();
    this.snapshot();
    if (n) {
      const k = this._selPitchIdx(n);
      if (k >= 0) {
        const np = this.degreePitch(d, n.p[k]);
        n.p.splice(k, 1); if (!n.p.includes(np)) n.p.push(np); n.p.sort((a, b) => a - b);
        this.sel.pitch = np;
      } else n.p = [this.degreePitch(d, n.p[n.p.length - 1])];
      n.c = 1; this.changed(); return;
    }
    if (this.sel && this.sel.rest) {
      const s = this.sel, pi = s.part;
      const g = this.proj.grid, want = Math.max(1, Math.round(this._durUnits()));
      const len = Math.min(s.l, want);
      const nt = { id: this._newId(pi), a: s.a, l: len, p: [this.degreePitch(d, this._refPitch(pi, s.a))], c: 1 };
      this._notes(pi).push(nt); this._sort(pi);
      this.sel = { part: pi, note: nt.id };
      this.changed();
    }
  }
  _durUnits() {
    const n16 = { 16: 1, 8: 2, 4: 4, 2: 8, 1: 16 }[this.dur] * (this.dot ? 1.5 : 1);
    return n16 / (4 / this.proj.grid);
  }
  setDuration(dur) {
    this.dur = dur;
    document.querySelectorAll("[data-dur]").forEach(b => b.classList.toggle("on", +b.dataset.dur === dur));
    const n = this.selNote();
    if (!n) return;
    this.snapshot();
    let u = this._durUnits();
    if (u !== Math.floor(u)) { this._refineGrid(); u = this._durUnits(); }
    n.l = Math.max(1, Math.round(u)); n.c = 1;
    this._clearRange(this.sel.part, n.a + 1, n.a + n.l, n);
    this.changed();
  }
  toggleDot() {
    this.dot = !this.dot;
    $("#dotBtn").classList.toggle("on", this.dot);
    if (this.selNote()) this.setDuration(this.dur);
  }
  // ------------------------------------------------------------ 加音符模式
  setAdding(on) {
    this.adding = on ?? !this.adding;
    $("#addBtn").classList.toggle("on", this.adding);
    document.body.classList.toggle("adding", this.adding);
    $("#ghost").style.display = "none";
    if (this.adding) {
      this.select(null);
      $("#selInfo").innerHTML = "<b>加音符模式</b>：在譜上點哪裡就加一個音（上下＝音高、左右＝位置，長度用右邊 16分/8分/4分…）。點已經有的音＝疊成和弦。按 N 或 Esc 結束";
    } else if (!this.sel) $("#selInfo").textContent = "點音符可以改；要加音符按左邊「✏️ 加音符」";
  }
  // 滑鼠位置 → {part, staff, 音高, 位置}
  _placeAt(cx, cy) {
    const paper = $("#edPaper"), pr = paper.getBoundingClientRect();
    let best = null, bd = 1e9;
    document.querySelectorAll("#edScore g.measure").forEach(g => {
      const m = parseInt((g.id || "").slice(1)) - 1; if (isNaN(m)) return;
      g.querySelectorAll(":scope > g.staff").forEach((sf, si) => {
        const lines = [...sf.querySelectorAll(":scope > path")].map(l => l.getBoundingClientRect());
        if (lines.length < 5) return;
        const top = Math.min(...lines.map(r => r.top)), bot = Math.max(...lines.map(r => r.bottom));
        const L = Math.min(...lines.map(r => r.left)), R = Math.max(...lines.map(r => r.right));
        const sp = (bot - top) / 4;
        const dy = cy < top - sp * 4 ? top - sp * 4 - cy : cy > bot + sp * 4 ? cy - bot - sp * 4 : 0;
        const dx = cx < L ? L - cx : cx > R ? cx - R : 0;
        const d = dy * 3 + dx;
        if (d < bd) { bd = d; best = { m, si, top, sp, L, R }; }
      });
    });
    if (!best || bd > 40) return null;
    const st = this.staves && this.staves[best.si]; if (!st) return null;
    const step = Math.round((cy - best.top) / (best.sp / 2));          // 從最上面那條線往下幾個「線/間」
    const LET = [0, 2, 4, 5, 7, 9, 11];
    const topD = st.clef === "F" ? 3 * 7 + 5 : 5 * 7 + 3;               // F 譜號最上線 A3，G 譜號 F5
    const d = topD - step, oct = Math.floor(d / 7), li = ((d % 7) + 7) % 7;
    const sharps = [3, 0, 4, 1, 5, 2, 6], flats = [6, 2, 5, 1, 4, 0, 3];  // F C G D A E B / B E A D G C F
    let acc = 0;
    if (st.fifths > 0 && sharps.slice(0, st.fifths).includes(li)) acc = 1;
    if (st.fifths < 0 && flats.slice(0, -st.fifths).includes(li)) acc = -1;
    const written = (oct + 1) * 12 + LET[li] + acc;
    const pitch = written - st.shift;
    const at = this._unitAt(cx, cy);
    if (!at) return null;
    const a = Math.max(0, Math.round(at.u));
    const yLine = best.top + step * best.sp / 2;
    const name = ["C", "D", "E", "F", "G", "A", "B"][li] + (acc > 0 ? "♯" : acc < 0 ? "♭" : "") + (oct);
    return { part: st.po.idx, pitch, a, y: yLine, step, sp: best.sp, top: best.top, name, written };
  }
  _ghost(cx, cy) {
    const g = $("#ghost"), pl = this._placeAt(cx, cy);
    if (!pl) { g.style.display = "none"; return; }
    const bar = this.proj.beats * this.proj.grid;
    // 畫面上對齊那一格的位置
    const lay = this.mLay && this.mLay[Math.floor(pl.a / bar)];
    let x = cx;
    if (lay) {
      const a = lay.a, paper = $("#edPaper"), pr = paper.getBoundingClientRect();
      for (let i = 0; i + 1 < a.length; i++) if (pl.a <= a[i + 1][0]) { const f = (pl.a - a[i][0]) / (a[i + 1][0] - a[i][0] || 1); x = a[i][1] + f * (a[i + 1][1] - a[i][1]) - paper.scrollLeft + pr.left + 5; break; }
    }
    g.querySelectorAll(".ledger").forEach(e => e.remove());
    for (let k = -2; k >= pl.step; k -= 2) { const e = document.createElement("div"); e.className = "ledger"; e.style.top = (pl.top + k * pl.sp / 2 - pl.y) + "px"; g.appendChild(e); }
    for (let k = 10; k <= pl.step; k += 2) { const e = document.createElement("div"); e.className = "ledger"; e.style.top = (pl.top + k * pl.sp / 2 - pl.y) + "px"; g.appendChild(e); }
    Object.assign(g.style, { display: "block", left: x + "px", top: pl.y + "px" });
    g.querySelector("b").textContent = `${pl.name}　第 ${Math.floor(pl.a / bar) + 1} 小節`;
  }
  addAt(cx, cy) {
    const pl = this._placeAt(cx, cy); if (!pl) return;
    const pi = pl.part, ns = this._notes(pi), kind = this.proj.parts[pi].kind;
    this.snapshot();
    const same = ns.find(n => n.a === pl.a);
    if (same && kind !== "melody") {
      if (!same.p.includes(pl.pitch)) same.p.push(pl.pitch);
      same.p.sort((x, y) => x - y); same.c = 1;
      this.sel = { part: pi, note: same.id, pitch: pl.pitch };
    } else {
      let f = 1;
      if (this._durUnits() !== Math.floor(this._durUnits())) { this._refineGrid(); f = 2; }
      const len = Math.max(1, Math.round(this._durUnits()));
      const a = pl.a * f;
      this._clearRange(pi, a, a + len);
      const nt = { id: this._newId(pi), a, l: len, p: [pl.pitch], c: 1 };
      ns.push(nt); this._sort(pi);
      this.sel = { part: pi, note: nt.id };
    }
    this.changed();
    if (this.player) this.player.previewNote && this.player.previewNote(pl.pitch);
  }

  _rangeNotes() {
    if (!this.sel || !this.sel.range) return [];
    const [a0, a1] = this.sel.range;
    return this._notes(this.sel.part).filter(n => n.a >= a0 && n.a <= a1);
  }
  _selPitchIdx(n) {
    if (!n || this.sel.pitch == null || n.p.length < 2) return -1;
    return n.p.indexOf(this.sel.pitch);
  }
  shiftPitch(d) {
    if (this.sel && this.sel.range) { const ns = this._rangeNotes(); if (!ns.length) return; this.snapshot(); ns.forEach(n => { n.p = n.p.map(x => x + d); n.c = 1; }); this.changed(); return; }
    const n = this.selNote(); if (!n) return;
    this.snapshot();
    const k = this._selPitchIdx(n);
    if (k >= 0) {
      const np = n.p[k] + d;
      n.p.splice(k, 1);
      if (!n.p.includes(np)) n.p.push(np);
      n.p.sort((a, b) => a - b);
      this.sel.pitch = np;
    } else n.p = n.p.map(x => x + d);
    n.c = 1; this.changed();
  }
  del() {
    if (this.sel && this.sel.range) {
      const ns = new Set(this._rangeNotes()); if (!ns.size) return;
      this.snapshot();
      const pi = this.sel.part; this.proj.parts[pi].notes = this._notes(pi).filter(n => !ns.has(n));
      this.ui.toast(`刪掉 ${ns.size} 個音（Ctrl+Z 可以救回來）`);
      this.sel = null; this.changed(); return;
    }
    const n = this.selNote(); if (!n) return;
    const k = this._selPitchIdx(n);
    if (k >= 0) { this.snapshot(); n.p.splice(k, 1); this.sel.pitch = null; this.changed(); return; }
    this.snapshot();
    const pi = this.sel.part, ns = this._notes(pi);
    ns.splice(ns.indexOf(n), 1);
    this.sel = null; this.changed();
  }
  split() {
    const n = this.selNote(); if (!n) return;
    if (n.l < 2) this._refineGrid();
    if (n.l < 2) return;
    this.snapshot();
    const h = Math.floor(n.l / 2);
    const m = { ...clone(n), id: this._newId(this.sel.part), a: n.a + h, l: n.l - h };
    n.l = h; this._notes(this.sel.part).push(m); this._sort(this.sel.part); this.changed();
  }
  lengthen(d) {
    const n = this.selNote(); if (!n) { this.ui.toast("先點一個音"); return; }
    if (d < 0 && n.l <= 1) { this._refineGrid(); }
    if (d < 0 && n.l <= 1) return;
    this.snapshot();
    n.l = Math.max(1, n.l + d); n.c = 1;
    if (d > 0) this._clearRange(this.sel.part, n.a + 1, n.a + n.l, n);
    this.changed();
  }
  merge() {
    const n = this.selNote(); if (!n) return;
    const ns = this._notes(this.sel.part).slice().sort((a, b) => a.a - b.a);
    const nx = ns.find(x => x.a >= n.a + n.l);
    if (!nx) return;
    this.snapshot();
    n.l = nx.a + nx.l - n.a;
    const arr = this._notes(this.sel.part); arr.splice(arr.indexOf(nx), 1);
    if (nx.p.join() !== n.p.join()) this.ui.toast("下一個音高不一樣：已經連成一個長音，音高用前面這個");
    this.changed();
  }
  moveSel(dir) {
    const pi = this.sel ? this.sel.part : 0;
    const ns = this._notes(pi).slice().sort((a, b) => a.a - b.a);
    if (!ns.length) return;
    const cur = this.selNote();
    let i = cur ? ns.indexOf(ns.find(x => x.id === cur.id)) + dir : (dir > 0 ? 0 : ns.length - 1);
    if (this.sel && this.sel.rest) i = dir > 0 ? ns.findIndex(x => x.a >= this.sel.a) : ns.map(x => x.a < this.sel.a).lastIndexOf(true);
    i = Math.max(0, Math.min(ns.length - 1, i));
    this.select({ part: pi, note: ns[i].id });
    this._scrollToSel();
  }
  _scrollToSel() {
    const id = this.sel && this.byNote[this.sel.part + ":" + this.sel.note];
    const el = id && document.getElementById(id[0]);
    if (el) this._scrollIntoView(el);
  }
  _scrollIntoView(el) {
    const paper = $("#edPaper"), sys = el.closest(".system") || el;
    const pb = paper.getBoundingClientRect(), sb = sys.getBoundingClientRect();
    if (sb.top < pb.top + 10 || sb.bottom > pb.bottom - 10) paper.scrollTop += sb.top - pb.top - 20;
  }
  async editChord(a) {
    const T = this.proj.transpose || 0;
    const ex = (this.proj.chords || []).find(c => c.a === a);
    const v = await uiAsk("和弦（例如 Dm7、B♭、C/E；空白＝刪掉）", ex ? chordLabel(ex, T, this.proj) : "");
    if (v === null) return;
    this.snapshot();
    this.proj.chords = (this.proj.chords || []).filter(c => c.a !== a);
    if (v.trim()) {
      const c = parseChord(v, T);
      if (!c) { this.ui.toast("看不懂這個和弦名稱"); return; }
      this.proj.chords.push({ a, ...c, c: 1 });
      this.proj.chords.sort((x, y) => x.a - y.a);
    }
    this.changed();
  }
  async editSection(a) {
    const ex = (this.proj.sections || []).find(s => s.a === a);
    const v = await uiAsk("段落名稱（例如 前奏、主歌、副歌、間奏；空白＝刪掉）", ex ? ex.label : "");
    if (v === null) return;
    this.snapshot();
    this.proj.sections = (this.proj.sections || []).filter(s => s.a !== a);
    if (v.trim()) { this.proj.sections.push({ a, label: v.trim() }); this.proj.sections.sort((x, y) => x.a - y.a); }
    this.changed();
  }
  addChordHere() {
    const n = this.selNote(); const a = n ? n.a : (this.sel && this.sel.rest ? this.sel.a : null);
    if (a == null) { this.ui.toast("先點一個音符或休止符，和弦會加在那個位置"); return; }
    this.editChord(a);
  }
  addSectionHere() {
    const n = this.selNote(); const a0 = n ? n.a : (this.sel && this.sel.rest ? this.sel.a : null);
    if (a0 == null) { this.ui.toast("先點一個音符，段落會從那一小節開始"); return; }
    const bar = this.proj.beats * this.proj.grid;
    this.editSection(Math.floor(a0 / bar) * bar);
  }
  addBars(n = 4) { this.snapshot(); const bar = this.proj.beats * this.proj.grid; const last = Math.max(this.proj.minUnits || 0, ...this.proj.parts.flatMap(p => p.notes.map(x => x.a + x.l))); this.proj.minUnits = Math.ceil(last / bar) * bar + n * bar; this.changed(); }

  // ------------------------------------------------------------ 移調、聲部
  setTranspose(t) {
    this.proj.transpose = Math.max(-11, Math.min(11, t));
    this._setupHeader(); this.changed();
  }
  _setupHeader() {
    const p = this.proj;
    $("#keyLbl").textContent = `1 = ${keyName(((p.key + (p.transpose || 0)) % 12 + 12) % 12, p.mode)}`;
    $("#trLbl").textContent = p.transpose ? (p.transpose > 0 ? `+${p.transpose}` : p.transpose) : "原調";
    $("#meterLbl").textContent = `${p.beats}/4　♩≈${Math.round(p.bpm || 90)}`;
    $("#chkChords").checked = p.view.showChords !== false;
    $("#chkConf").checked = p.view.showConf !== false;
    $("#chkLyrics").checked = p.view.showLyrics !== false;
  }
  _buildPartsPanel() {
    const box = $("#partsList");
    const p = this.proj;
    box.innerHTML = p.parts.map((part, i) => {
      const po = p.view.parts[i];
      const opts = Object.entries(INSTRUMENTS).map(([k, v]) => `<option value="${k}" ${k === po.inst ? "selected" : ""}>${v.name}</option>`).join("");
      const col = `var(${PART_COLORS[part.kind] || "--other"})`;
      return `<div class="prow"><label><input type="checkbox" data-vis="${i}" ${po.visible ? "checked" : ""}><i style="background:${col}"></i>${part.name}</label>
        <select data-inst="${i}">${opts}</select>
        <button class="mini" data-solo="${i}" title="只看這個（分譜）">只看這個</button></div>`;
    }).join("") + `<div class="prow"><button class="mini" id="showAll">全部顯示（總譜）</button>
      ${p._preBand ? `<button class="mini" id="bandUndo">↩ 改回原本分法</button>` : `<button class="mini" id="bandBtn" title="不分鋼琴、貝斯，照音域分成長笛、豎笛、薩克斯、法國號、上低音號、長號、低音號">🎺 改成管樂團分部</button>`}</div>`;
    box.querySelectorAll("[data-vis]").forEach(c => c.onchange = () => { p.view.parts[+c.dataset.vis].visible = c.checked; this.changed(); });
    box.querySelectorAll("[data-inst]").forEach(s => s.onchange = () => { p.view.parts[+s.dataset.inst].inst = s.value; this.changed(); });
    box.querySelectorAll("[data-solo]").forEach(b => b.onclick = () => { p.view.parts.forEach((x, i) => x.visible = i === +b.dataset.solo); this._buildPartsPanel(); this.changed(); });
    $("#showAll").onclick = () => { p.view.parts.forEach(x => x.visible = true); this._buildPartsPanel(); this.changed(); };
    if ($("#bandBtn")) $("#bandBtn").onclick = () => this.toBand();
    if ($("#bandUndo")) $("#bandUndo").onclick = () => {
      const o = JSON.parse(p._preBand); p.parts = o.parts; p.view.parts = o.view; delete p._preBand;
      this.sel = null; this._buildPartsPanel(); this.changed(); this.ui.toast("改回原本的分法了");
    };
  }
  // 管樂團：獨奏留著，其他（管樂組、吉他、鋼琴、貝斯）全部合起來，照音域分到各聲部
  toBand(quiet) {
    const p = this.proj;
    p._preBand = JSON.stringify({ parts: p.parts, view: p.view.parts });
    const keep = [], keepView = [], pool = [];
    p.parts.forEach((part, i) => {
      if (part.kind === "melody") { keep.push(part); keepView.push({ ...p.view.parts[i], idx: keep.length - 1 }); }
      else for (const n of part.notes) pool.push(n);
    });
    const voices = BAND_VOICES.map(v => ({ ...v, notes: [] }));
    const key = n => n.a + ":" + n.l;
    for (const v of voices) {
      const byTime = {};
      for (const n of pool) {
        const ps = n.p.filter(m => m >= v.lo && m <= v.hi);
        if (!ps.length) continue;
        const k = key(n);
        if (byTime[k]) { for (const m of ps) if (!byTime[k].p.includes(m)) byTime[k].p.push(m); byTime[k].c = Math.min(byTime[k].c, n.c ?? 1); }
        else byTime[k] = { a: n.a, l: n.l, p: ps.slice(), c: n.c ?? 1 };
      }
      // 同一聲部最多 2 個音（一部、二部）：留最上面兩個
      v.notes = Object.values(byTime).map((n, j) => ({ ...n, id: `${v.id}${j}`, p: n.p.sort((a, b) => a - b).slice(-2) }))
        .sort((x, y) => x.a - y.a);
      // 重疊的音截短，免得同一聲部疊成一團
      for (let j = 0; j + 1 < v.notes.length; j++) {
        const a = v.notes[j], b = v.notes[j + 1];
        if (b.a < a.a + a.l && b.a > a.a) a.l = b.a - a.a;
        if (b.a === a.a) { for (const m of b.p) if (!a.p.includes(m)) a.p.push(m); a.p = a.p.sort((x, y) => x - y).slice(-2); a.l = Math.max(a.l, b.l); v.notes.splice(j + 1, 1); j--; }
      }
    }
    for (const v of voices) {
      if (v.notes.length < 8) continue;
      keep.push({ id: v.id, name: v.name, kind: "poly", inst: v.inst, notes: v.notes });
      keepView.push({ idx: keep.length - 1, inst: v.inst, visible: true });
    }
    p.parts = keep; p.view.parts = keepView;
    this.sel = null; this._buildPartsPanel(); this.changed();
    if (!quiet) this.ui.toast(`分成 ${keep.length - 1} 個管樂聲部（照音域大概分的，可以再改）。不要的話按「改回原本分法」`);
  }

  // ------------------------------------------------------------ 混音
  _buildMixer() {
    const pl = this.player, box = $("#mixer");
    $("#modeMix").disabled = $("#modeStems").disabled = !pl.hasAudio;
    $("#modeStems").style.display = pl.stems.length ? "" : "none";
    $("#minusOne").style.display = pl.stems.length ? "" : "none";
    $("#noAudio").style.display = pl.hasAudio ? "none" : "";
    box.innerHTML = pl.stems.map((s, i) => `<div class="mrow"><span>${s.name}</span>
      <button class="mini" data-mute="${i}">靜音</button><button class="mini" data-solo2="${i}">獨奏</button>
      <input type="range" min="0" max="1.5" step="0.05" value="${s.vol}" data-vol="${i}"></div>`).join("") +
      `<div class="mrow"><span>譜的聲音（合成）</span><button class="mini ${pl.synthOn ? "on" : ""}" id="synthBtn">${pl.synthOn ? "開" : "關"}</button>
       <input type="range" min="0" max="2" step="0.1" value="1" id="synthVol"></div>`;
    box.querySelectorAll("[data-mute]").forEach(b => b.onclick = () => { const s = pl.stems[+b.dataset.mute]; s.mute = !s.mute; b.classList.toggle("on", s.mute); pl.applyVolumes(); });
    box.querySelectorAll("[data-solo2]").forEach(b => b.onclick = () => { const s = pl.stems[+b.dataset.solo2]; s.solo = !s.solo; b.classList.toggle("on", s.solo); pl.applyVolumes(); });
    box.querySelectorAll("[data-vol]").forEach(r => r.oninput = () => { pl.stems[+r.dataset.vol].vol = +r.value; pl.applyVolumes(); });
    $("#synthBtn").onclick = () => { pl.synthOn = !pl.synthOn; this._buildMixer(); };
    $("#synthVol").oninput = e => pl.synthVol = +e.target.value;
    this._modeBtns();
  }
  _modeBtns() {
    $("#modeMix").classList.toggle("on", this.player.mode === "mix");
    $("#modeStems").classList.toggle("on", this.player.mode === "stems");
    $("#mixer").classList.toggle("dim", this.player.mode !== "stems");
  }
  minusOne() {
    // 把獨奏那軌關掉，留伴奏給你吹
    const pl = this.player;
    if (!pl.stems.length) return;
    pl.setMode("stems");
    const leadPart = this.proj.parts.find(p => p.kind === "melody");
    const src = this.proj.audio.vocals ? "vocals" : "other";
    for (const s of pl.stems) s.mute = s.key === src;
    pl.applyVolumes(); this._buildMixer();
    this.ui.toast(src === "vocals" ? "已經把獨奏/主旋律那軌關掉了，跟著伴奏吹吧 🎺" : "獨奏混在「管樂/其他」裡，已經把那軌關掉（其他管樂也會一起消失）");
  }

  // ------------------------------------------------------------ 播放跟譜
  _onTick(t, playing, force) {
    const pl = this.player;
    $("#tNow").textContent = fmt(t);
    $("#tDur").textContent = fmt(pl.dur);
    if (!this._seeking) $("#seek").value = pl.dur ? t / pl.dur * 1000 : 0;
    this._drawWave(t);
    $("#playBtn").textContent = playing ? "⏸" : "▶";
    if (this.view === "curve") {
      const paper = $("#edPaper"), x = 46 + t * (this.cvPx || 110);
      if (this.follow && playing && (x < paper.scrollLeft + 60 || x > paper.scrollLeft + paper.clientWidth - 80)) paper.scrollLeft = Math.max(0, x - paper.clientWidth * 0.25);
      this._drawCurve();
    }
    const u = pl.map.timeToUnit(t);
    // 亮起正在響的音
    const on = [];
    if (playing || t > 0) {
      this.proj.parts.forEach((p, pi) => {
        if (!this.proj.view.parts[pi].visible) return;
        for (const n of p.notes) if (n.a <= u && u < n.a + n.l) (this.byNote[pi + ":" + n.id] || []).forEach(id => on.push(id));
      });
    }
    const key = on.join(",");
    if (key !== this._lastKey) {
      this._lastKey = key;
      this.lastPlaying.forEach(id => { const e = document.getElementById(id); if (e) e.classList.remove("playing"); });
      on.forEach(id => { const e = document.getElementById(id); if (e) e.classList.add("playing"); });
      this.lastPlaying = on;
    }
    this._placePlayhead(u, playing || t > 0.05, playing);
    // 現在的和弦
    const chs = this.proj.chords || [];
    let cur = null; for (const c of chs) { if (c.a <= u) cur = c; else break; }
    const lab = cur ? chordLabel({ ...cur, bass: null }, this.proj.transpose || 0, this.proj) : null;
    document.querySelectorAll("#chordStrip .cd").forEach(d => d.classList.toggle("now", d.dataset.lab === lab));
    // A-B 顯示
    const L = pl.loop;
    $("#abLbl").textContent = L ? `${fmt(L[0])} ~ ${fmt(L[1])}` : (this._aMark != null ? `A ${fmt(this._aMark)} ~ ?` : "");
  }

  // ------------------------------------------------------------ 寫譜動畫（AI 扒完時）
  animateWrite() {
    const box = $("#edScore");
    const ids = [];
    const all = [];
    for (const [eid, info] of Object.entries(this.map)) if (info.note) all.push([info.unit, eid, info.staff]);
    all.sort((a, b) => a[0] - b[0]);
    box.classList.add("writing");
    const groups = [];
    for (const it of all) { if (!groups.length || groups[groups.length - 1][0] !== it[0]) groups.push([it[0], []]); groups[groups.length - 1][1].push(it); }
    const interval = Math.max(20, Math.min(120, 30000 / Math.max(1, groups.length)));
    let k = 0;
    const tag = $("#writeTag");
    tag.style.display = "block";
    const step = () => {
      if (k >= groups.length || !box.classList.contains("writing")) { box.classList.remove("writing"); tag.style.display = "none"; return; }
      document.querySelectorAll("#edScore .hot").forEach(e => e.classList.remove("hot"));
      let last = null;
      for (const [, eid] of groups[k][1]) {
        const e = document.getElementById(eid); if (!e) continue;
        e.classList.add("on", "hot"); last = e;
        const bm = e.closest(".beam"); if (bm) bm.classList.add("on");
      }
      if (last) {
        this._scrollIntoView(last);
        const pb = $("#edPaper").getBoundingClientRect(), b = last.getBoundingClientRect();
        tag.style.left = (b.right - pb.left + 10) + "px"; tag.style.top = (b.top - pb.top - 6) + "px";
      }
      $("#writeCount").textContent = `寫譜中 ${Math.round((k + 1) / groups.length * 100)}%`;
      k++; setTimeout(step, interval);
    };
    $("#writeCount").textContent = "寫譜中…";
    setTimeout(step, 300);
    this._stopWriting = () => { box.classList.remove("writing"); tag.style.display = "none"; $("#writeCount").textContent = ""; };
  }

  // ------------------------------------------------------------ 匯出
  async exportAs(kind) {
    const p = this.proj, title = p.title;
    const vis = p.view.parts.filter(x => x.visible);
    const tk = await newToolkit();
    const pdfPages = (opts, sub) => {
      const { mei } = buildMEI(p, { ...this.meiOpts(), ...opts, title: sub ? `${title}　${sub}` : title });
      tk.setOptions({ pageWidth: 2100, pageHeight: 2970, scale: 42, adjustPageHeight: false, breaks: "auto",
        header: "auto", footer: "auto", systemDivider: "none", pageMarginLeft: 90, pageMarginRight: 70, pageMarginTop: 70, pageMarginBottom: 70 });
      tk.loadData(mei);
      const out = [];
      for (let i = 1; i <= tk.getPageCount(); i++) out.push(tk.renderToSVG(i));
      return out;
    };
    const post = async body => {
      this.ui.status(`匯出中…`);
      const r = await (await fetch("/api/export", { method: "POST", body: JSON.stringify({ id: this.pid, ...body }) })).json();
      this.ui.status(r.ok ? `匯出好了：<b>${r.path}</b>` : `<span style="color:var(--err)">匯出失敗：${r.msg}</span>`);
    };
    const sub = vis.length === p.parts.length ? "總譜" : vis.map(x => p.parts[x.idx].name).join("、");
    if (kind === "pdf") return post({ kind, name: `${title}_${sub}`, svgs: pdfPages({}, sub) });
    if (kind === "pdfparts") {
      for (const po of vis) {
        const one = p.view.parts.map(x => ({ ...x, visible: x.idx === po.idx }));
        const nm = p.parts[po.idx].name + (po.inst !== "c" ? "_" + INSTRUMENTS[po.inst].name : "");
        await post({ kind: "pdf", name: `${title}_分譜_${nm}`, svgs: pdfPages({ parts: one }, nm), open: false });
      }
      return fetch("/open", { method: "POST", body: JSON.stringify({ project: this.pid, path: "匯出" }) });
    }
    if (kind === "midi") {
      const { mei } = buildMEI(p, { ...this.meiOpts(), parts: p.view.parts.map(x => ({ ...x, inst: "c" })) });
      tk.loadData(mei);
      return post({ kind, name: `${title}_${sub}`, data: tk.renderToMIDI() });
    }
    if (kind === "musicxml") return post({ kind, name: `${title}_${sub}`, parts: p.view.parts, transpose: p.transpose || 0 });
    if (kind === "mei") { const { mei } = buildMEI(p, this.meiOpts()); return post({ kind, name: `${title}_${sub}`, data: mei }); }
  }

  // ------------------------------------------------------------ 事件
  _bind() {
    const box = $("#edScore");
    box.addEventListener("click", e => {
      if (this._stopWriting) { this._stopWriting(); this._stopWriting = null; }
      const cd = e.target.closest(".cbar");
      if (cd) { const a = +cd.dataset.bar * this.proj.beats * this.proj.grid; this.player.seek(this.player.map.unitToTime(a)); return; }
      if (this._justScrubbed) { this._justScrubbed = false; return; }
      if (this.view === "curve") return;      // 音高曲線自己處理點擊
      if (this.adding) { this.addAt(e.clientX, e.clientY); return; }
      const h = this._hit(e.target) || this._nearest(e.clientX, e.clientY);
      const go = u => { if (u != null && this.player) this.player.seek(this.player.map.unitToTime(u)); };
      if (!h) {
        this.select(null);
        const at = this._unitAt(e.clientX, e.clientY);   // 點空白處：從那裡開始播
        if (at) go(at.u);
        return;
      }
      const [eid, info] = h;
      if (info.chord != null) { this.editChord(info.chord); return; }
      if (eid.startsWith("sec-")) { this.editSection(+eid.slice(4)); return; }
      if (info.note && (e.ctrlKey || e.metaKey) && this.sel && this.sel.part === info.part) {
        // Ctrl＋點：從上一個選的音到這個音，整段選起來
        const cur = this.selNote();
        const a0 = this.sel.range ? this.sel.range[0] : (cur ? cur.a : info.a);
        const a1 = info.a;
        this.select({ part: info.part, range: [Math.min(a0, a1), Math.max(a0, a1)] });
        return;
      }
      if (info.note) {
        // 和弦裡點到某一顆音：只選那一顆（Shift＋點＝整個和弦）
        const whole = e.shiftKey || info.pitch == null;
        this.select({ part: info.part, note: info.note, pitch: whole ? null : info.pitch });
      } else if (info.rest) this.select({ part: info.part, rest: true, a: info.a, l: info.l, eid });
      go(info.unit ?? info.a);
      if (e.detail === 2 || e.altKey) this.player.play();
    });
    box.addEventListener("dblclick", e => {
      const h = this._hit(e.target);
      if (h && String(h[0]).startsWith("sec-")) this.editSection(+h[0].slice(4));
    });
    document.addEventListener("keydown", e => {
      if (!this.proj || !this.root.classList.contains("show")) return;
      if (e.target.closest && e.target.closest("input,select,textarea")) return;
      const k = e.key;
      if (k === " ") { e.preventDefault(); this.player.toggle(); return; }
      if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? this.doRedo() : this.doUndo(); return; }
      if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "y") { e.preventDefault(); this.doRedo(); return; }
      if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "s") { e.preventDefault(); this.save(); return; }
      if (k >= "1" && k <= "7" && !e.ctrlKey) { this.setDegree(+k); return; }
      if (k === "0" || k === "Delete" || k === "Backspace") { e.preventDefault(); this.del(); return; }
      if (k === "ArrowUp") { e.preventDefault(); this.shiftPitch(e.shiftKey || e.ctrlKey ? 12 : 1); return; }
      if (k === "ArrowDown") { e.preventDefault(); this.shiftPitch(e.shiftKey || e.ctrlKey ? -12 : -1); return; }
      if (k === "ArrowRight") { e.preventDefault(); this.moveSel(1); return; }
      if (k === "ArrowLeft") { e.preventDefault(); this.moveSel(-1); return; }
      const dk = { z: 16, x: 8, c: 4, v: 2, b: 1 }[k.toLowerCase()];
      if (dk && !e.ctrlKey) { this.setDuration(dk); return; }
      if (k === ".") { this.toggleDot(); return; }
      if (k.toLowerCase() === "s" && !e.ctrlKey) { this.split(); return; }
      if (k.toLowerCase() === "m") { this.merge(); return; }
      if (k === "=" || k === "+") { this.lengthen(1); return; }
      if (k === "-" || k === "_") { this.lengthen(-1); return; }
      if (k === "Escape") { this.select(null); return; }
      if (k.toLowerCase() === "l" && !e.ctrlKey) { e.preventDefault(); this.editLyric(); return; }
      if (k.toLowerCase() === "n" && !e.ctrlKey) { e.preventDefault(); this.setAdding(); return; }
      if (k === "Escape" && this.adding) { this.setAdding(false); return; }
      if (k === "[") { this.setA(); return; }
      if (k === "]") { this.setB(); return; }
    });
    // 拖拉播放線
    $("#edPaper").addEventListener("pointerdown", e => {
      if (e.target.id !== "playhead" || !this.player) return;
      e.preventDefault();
      const row = this.mLay && this.mLay[Math.floor(this.player.map.timeToUnit(this.player.time) / (this.proj.beats * this.proj.grid))];
      const wasPlaying = this.player.playing;
      if (wasPlaying) this.player.pause();
      document.body.classList.add("scrub");
      const mv = ev => {
        const at = this._unitAt(ev.clientX, ev.clientY, null);
        if (at) this.player.seek(this.player.map.unitToTime(Math.max(0, at.u)));
      };
      const up = () => {
        document.removeEventListener("pointermove", mv); document.removeEventListener("pointerup", up);
        document.body.classList.remove("scrub"); this._justScrubbed = true; setTimeout(() => this._justScrubbed = false, 50);
        if (wasPlaying) this.player.play();
      };
      document.addEventListener("pointermove", mv); document.addEventListener("pointerup", up);
    });
    $("#edPaper").addEventListener("pointermove", e => { if (this.adding) this._ghost(e.clientX, e.clientY); });
    $("#edPaper").addEventListener("pointerleave", () => $("#ghost").style.display = "none");
    $("#edPaper").addEventListener("scroll", () => $("#ghost").style.display = "none");
    $("#addBtn").onclick = () => this.setAdding();
    $("#seek").addEventListener("pointerdown", () => this._seeking = true);
    $("#seek").addEventListener("pointerup", () => this._seeking = false);
    $("#edPaper").addEventListener("wheel", e => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      this.zoom = Math.max(20, Math.min(80, this.zoom + (e.deltaY < 0 ? 4 : -4)));
      this.render();
    }, { passive: false });
    new ResizeObserver(() => { if (this.proj && this.root.classList.contains("show")) { clearTimeout(this._rz); this._rz = setTimeout(() => this.render(), 200); } }).observe($("#edScore"));
  }
  // ------------------------------------------------------------ 歌詞
  _lyPart() {
    if (this.sel && this.sel.part != null) return this.sel.part;
    let i = this.proj.parts.findIndex(p => p.id === "lead");
    if (i < 0) i = this.proj.parts.findIndex(p => p.kind === "melody");
    return Math.max(0, i);
  }
  async editLyric() {
    const n = this.selNote(); if (!n) { this.ui.toast("先點一個音，再按 L 打這個音的歌詞"); return; }
    const v = await uiAsk("這個音的歌詞（空白＝刪掉）", n.ly || "");
    if (v === null) return;
    this.snapshot();
    if (v.trim()) n.ly = v.trim(); else delete n.ly;
    this.changed();
    this.moveSel(1);
  }
  lyricsFill(text) {
    if (!text || !text.trim()) { this.ui.toast("先把歌詞貼進框框"); return; }
    const pi = this._lyPart(), ns = this._notes(pi).slice().sort((a, b) => a.a - b.a);
    const cur = this.selNote();
    let i = cur ? ns.findIndex(x => x.id === cur.id) : 0; if (i < 0) i = 0;
    const toks = text.match(/[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]|[A-Za-z0-9'’À-ÿ]+/g) || [];
    this.snapshot();
    let k = 0;
    for (; k < toks.length && i < ns.length; k++, i++) ns[i].ly = toks[k];
    this.changed();
    this.ui.toast(`填了 ${k} 個字` + (k < toks.length ? `（音不夠，剩 ${toks.length - k} 個字沒地方放）` : ""));
  }
  lyricsClear() {
    const pi = this._lyPart();
    this.snapshot();
    for (const n of this._notes(pi)) delete n.ly;
    this.changed();
  }
  lyricsAuto() {
    if (!this.proj.audio || !this.proj.audio.vocals) { this.ui.toast("這首沒有人聲分軌，抓不了歌詞（可以用「自己貼歌詞」）", true); return; }
    this._lyRid = Math.random().toString(36).slice(2);
    this._lyPid = this.pid;
    this.ui.toast("開始抓歌詞，好了會自己填上（可以繼續看譜）");
    $("#lyBtn").textContent = "🎤 抓歌詞中…";
    fetch("/api/lyrics", { method: "POST", body: JSON.stringify({ id: this.pid, rid: this._lyRid }) });
  }
  onLyricsEvent(v) {
    if (!v || v.rid !== this._lyRid) return;
    if (v.state === "log") { $("#lyBtn").textContent = "🎤 " + (v.msg || "").trim().slice(0, 22); return; }
    $("#lyBtn").textContent = "🎤 歌詞 ▾";
    this._lyRid = null;
    if (v.state === "error") { this.ui.toast(v.msg || "抓不到歌詞", true); return; }
    if (this.pid !== this._lyPid) return;
    const pi = v.part ?? this._lyPart(), ns = this._notes(pi);
    this.snapshot();
    for (const n of ns) { if (v.map[n.id]) n.ly = v.map[n.id]; else delete n.ly; }
    this.proj.view.showLyrics = true; $("#chkLyrics").checked = true;
    this.changed();
    this.ui.toast(`歌詞好了（${v.src}，對上 ${v.n} 個音）。不對的字：點音按 L 改`);
  }

  setA() { this._aMark = this.player.time; this.player.loop = null; this._onTick(this.player.time, this.player.playing); }
  setB() {
    const b = this.player.time;
    if (this._aMark == null || b <= this._aMark + 0.3) { this.ui.toast("先按 A（或 [ 鍵）設定起點，再到結束的地方按 B"); return; }
    this.player.loop = [this._aMark, b]; this._aMark = null;
    $("#abBtn").classList.add("on");
    this._onTick(this.player.time, this.player.playing);
  }
  clearAB() { this.player.loop = null; this._aMark = null; $("#abBtn").classList.remove("on"); this._onTick(this.player.time, this.player.playing); }
  close() { if (this.player) { this.player.destroy(); this.player = null; } if (this.dirty) this.save(); }
}

function fmt(t) { t = Math.max(0, t || 0); return `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`; }
