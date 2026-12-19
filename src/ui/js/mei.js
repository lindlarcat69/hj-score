// 專案資料 -> MEI（給 verovio 畫五線譜）
// 單位：專案裡的 a / l 是「格」，每拍 grid 格

export const INSTRUMENTS = {
  c:      { name: "C 調（實際音高）", shift: 0 },
  bb:     { name: "B♭ 小號", shift: 2 },
  bbcl:   { name: "B♭ 單簧管", shift: 2 },
  eb:     { name: "E♭ 中音薩克斯風", shift: 9 },
  tenor:  { name: "B♭ 次中音薩克斯風", shift: 14 },
  f:      { name: "F 法國號", shift: 7 },
  tbn:    { name: "長號（低音譜號）", shift: 0, clef: "F" },
  guitar: { name: "吉他（高八度記譜）", shift: 12 },
  bass:   { name: "貝斯（高八度記譜）", shift: 12, clef: "F" },
  euph:   { name: "上低音號（低音譜號）", shift: 0, clef: "F" },
  tuba:   { name: "低音號 Tuba（低音譜號）", shift: 0, clef: "F" },
};

// 管樂團：照音域大概分（實際音高 MIDI）
export const BAND_VOICES = [
  { id: "fl",  name: "長笛",             inst: "c",     lo: 77, hi: 127 },
  { id: "cl",  name: "豎笛",             inst: "bbcl",  lo: 67, hi: 76 },
  { id: "as",  name: "中音薩克斯風",     inst: "eb",    lo: 61, hi: 66 },
  { id: "hn",  name: "法國號",           inst: "f",     lo: 55, hi: 60 },
  { id: "eu",  name: "次中音薩克斯／上低音號", inst: "euph", lo: 48, hi: 54 },
  { id: "tb",  name: "長號",             inst: "tbn",   lo: 41, hi: 47 },
  { id: "tu",  name: "低音號 Tuba",      inst: "tuba",  lo: 0,  hi: 40 },
];

const SHARP_NAMES = ["c", "c", "d", "d", "e", "f", "f", "g", "g", "a", "a", "b"];
const SHARP_ACC   = [null, "s", null, "s", null, null, "s", null, "s", null, "s", null];
const FLAT_NAMES  = ["c", "d", "d", "e", "e", "f", "g", "g", "a", "a", "b", "b"];
const FLAT_ACC    = [null, "f", null, "f", null, null, "f", null, "f", null, "f", null];
const MAJOR_FIFTHS = { 0: 0, 7: 1, 2: 2, 9: 3, 4: 4, 11: 5, 6: 6, 1: -5, 8: -4, 3: -3, 10: -2, 5: -1 };
const STEPS = ["c", "d", "e", "f", "g", "a", "b"];
const SHARP_ORDER = ["f", "c", "g", "d", "a", "e", "b"];
const FLAT_ORDER = ["b", "e", "a", "d", "g", "c", "f"];
export const NOTE_NAMES_FLAT = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"];
export const NOTE_NAMES_SHARP = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];

export function keyFifths(pc, mode) {
  const majorPc = mode === "minor" ? (pc + 3) % 12 : pc;
  return MAJOR_FIFTHS[((majorPc % 12) + 12) % 12];
}
export function keyName(pc, mode) {
  const f = keyFifths(pc, mode);
  const nm = (f < 0 ? NOTE_NAMES_FLAT : NOTE_NAMES_SHARP)[((pc % 12) + 12) % 12];
  return nm + (mode === "minor" ? "m" : "");
}

// 依調號把 midi 拼成 (步, 升降, 八度)
export function makeSpeller(fifths) {
  // 調號裡每個音級的升降
  const keyAcc = {};
  if (fifths > 0) SHARP_ORDER.slice(0, fifths).forEach(s => keyAcc[s] = 1);
  if (fifths < 0) FLAT_ORDER.slice(0, -fifths).forEach(s => keyAcc[s] = -1);
  // 調內音：每個 pitch class 對應的步
  const scale = {};
  for (const st of STEPS) {
    const base = { c: 0, d: 2, e: 4, f: 5, g: 7, a: 9, b: 11 }[st];
    const pc = (base + (keyAcc[st] || 0) + 12) % 12;
    scale[pc] = [st, keyAcc[st] || 0];
  }
  const useFlat = fifths < 0;
  return function spell(midi) {
    const pc = ((midi % 12) + 12) % 12;
    let step, alt;
    if (scale[pc]) [step, alt] = scale[pc];
    else if (useFlat) { step = FLAT_NAMES[pc]; alt = FLAT_ACC[pc] ? -1 : 0; }
    else { step = SHARP_NAMES[pc]; alt = SHARP_ACC[pc] ? 1 : 0; }
    const base = { c: 0, d: 2, e: 4, f: 5, g: 7, a: 9, b: 11 }[step];
    const oct = Math.round((midi - base - alt) / 12) - 1;
    return { step, alt, oct, keyAlt: keyAcc[step] || 0 };
  };
}

const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

// 長度（16 分音符為單位）-> 能寫的音符長度
const VALUES = [[16, 1, 0], [12, 2, 1], [8, 2, 0], [6, 4, 1], [4, 4, 0], [3, 8, 1], [2, 8, 0], [1, 16, 0]];
function decompose(n16) {
  const out = [];
  while (n16 > 0) {
    const v = VALUES.find(v => v[0] <= n16);
    out.push(v); n16 -= v[0];
  }
  return out;
}

// 把一段長度在小節內依拍子切開（切分音用連結線，比較好讀）
function splitForBeats(start16, len16, beat16, bar16) {
  const segs = [];
  let pos = start16, rem = len16;
  while (rem > 0) {
    const inBeat = pos % beat16;
    let take;
    const half = bar16 / 2;
    const direct = VALUES.some(v => v[0] === rem);
    const crossesHalf = beat16 * 4 === bar16 && pos < half && pos + rem > half;
    if (inBeat === 0 && direct && (!crossesHalf || rem <= 8 || pos === 0)) {
      take = rem;  // 拍點上、剛好是一個音符長度（含附點）就直接寫
    } else if (inBeat === 0) {
      // 在拍點上：可以吃好幾拍
      const whole = Math.floor(rem / beat16) * beat16;
      if (whole > 0) {
        take = whole;
        // 4/4 不要跨過第 3 拍中間（例外：整小節、二分音符在 1、3 拍）
        if (bar16 % 2 === 0 && beat16 * 4 === bar16 && pos < half && pos + take > half && !(pos === 0 && take === bar16)) {
          if (!(take === 12 && pos === 0)) take = half - pos;
        }
      } else take = rem;
    } else {
      take = Math.min(rem, beat16 - inBeat);
    }
    for (const v of decompose(take)) segs.push(v);
    pos += take; rem -= take;
  }
  return segs; // [[n16, dur, dots], ...]
}

/**
 * 產生 MEI
 * proj: 專案；opt: { parts:[{idx, inst, visible}], transpose, showChords, showSections, confLow, title, subtitle }
 * 回傳 { mei, map }  map: 元素 id -> {part, note, unit}
 */
export function buildMEI(proj, opt = {}) {
  const g = proj.grid || 2;
  const to16 = 4 / g;                 // 1 格 = 幾個 16 分音符
  const beats = proj.beats || 4;
  const bar = beats * g;              // 1 小節幾格
  const bar16 = bar * to16, beat16 = 4;
  const T = opt.transpose || 0;
  const confLow = opt.confLow ?? 0.45;
  const concertKey = ((proj.key + T) % 12 + 12) % 12;

  // 要顯示的聲部 -> 譜表
  const staves = [];
  const pOpts = opt.parts || proj.parts.map((p, i) => ({ idx: i, inst: p.inst || "c", visible: true }));
  for (const po of pOpts) {
    if (!po.visible) continue;
    const part = proj.parts[po.idx];
    if (!part) continue;
    const inst = INSTRUMENTS[po.inst] || INSTRUMENTS.c;
    const shift = inst.shift + T;
    const keyPc = ((proj.key + shift) % 12 + 12) % 12;
    const fifths = keyFifths(keyPc, proj.mode);
    const short = { bb: "B♭", bbcl: "B♭ Cl.", eb: "E♭ A.Sax", tenor: "B♭ T.Sax", f: "F Hn.", tbn: "Tbn." }[po.inst];
    const instLabel = short ? `${part.name} ${short}` : part.name;
    if (part.kind === "piano") {
      staves.push({ part, po, shift, fifths, clef: "G", label: instLabel, abbr: "Pno.", filter: m => m >= 60, group: "piano" });
      staves.push({ part, po, shift, fifths, clef: "F", label: "", abbr: "", filter: m => m < 60, group: "piano" });
    } else {
      let clef = inst.clef || "G";
      if (!inst.clef) {
        const ps = part.notes.flatMap(n => n.p.map(x => x + shift)).sort((a, b) => a - b);
        const med = ps.length ? ps[Math.floor(ps.length / 2)] : 67;
        if (med < 55 || part.kind === "bass") clef = "F";
      }
      staves.push({ part, po, shift, fifths, clef, label: instLabel, abbr: (part.short || part.name).slice(0, 4), filter: null });
    }
  }
  const lastUnit = Math.max(bar, ...proj.parts.flatMap(p => p.notes.map(n => n.a + n.l)), proj.minUnits || 0);
  const nBars = Math.max(1, Math.ceil(lastUnit / bar));
  const map = {};

  // ---- scoreDef
  let sd = `<scoreDef meter.count="${beats}" meter.unit="4">`;
  sd += `<staffGrp symbol="bracket" bar.thru="false">`;
  let open = false;
  staves.forEach((s, i) => {
    const n = i + 1;
    if (s.group === "piano" && s.clef === "G") { sd += `<staffGrp symbol="brace" bar.thru="true">`; open = true; }
    const ks = s.fifths === 0 ? "0" : (s.fifths > 0 ? `${s.fifths}s` : `${-s.fifths}f`);
    sd += `<staffDef n="${n}" lines="5" clef.shape="${s.clef}" clef.line="${s.clef === "G" ? 2 : 4}" key.sig="${ks}">`;
    if (s.label) sd += `<label>${esc(s.label)}</label><labelAbbr>${esc(s.abbr)}</labelAbbr>`;
    sd += `</staffDef>`;
    if (open && s.group === "piano" && s.clef === "F") { sd += `</staffGrp>`; open = false; }
  });
  if (open) sd += `</staffGrp>`;
  sd += `</staffGrp></scoreDef>`;

  // ---- 每個譜表：把音切進小節
  const perStaff = staves.map((s, si) => {
    const spell = makeSpeller(s.fifths);
    const evs = [];
    for (const nt of s.part.notes) {
      let ps = nt.p.map(x => x + s.shift);
      if (s.filter) ps = ps.filter((x, k) => s.filter(nt.p[k]));
      if (!ps.length) continue;
      evs.push({ a: nt.a, l: nt.l, ps, nt });
    }
    evs.sort((x, y) => x.a - y.a);
    // 去重疊
    for (let i = 0; i + 1 < evs.length; i++) if (evs[i].a + evs[i].l > evs[i + 1].a) evs[i].l = Math.max(1, evs[i + 1].a - evs[i].a);
    return { s, si, spell, evs };
  });

  let body = "";
  for (let m = 0; m < nBars; m++) {
    const m0 = m * bar, m1 = m0 + bar;
    let ms = `<measure n="${m + 1}" xml:id="m${m + 1}">`;
    const extras = [];
    for (const ps of perStaff) {
      const { s, si, spell, evs } = ps;
      const items = []; // {t16, n16, kind, ...}
      let cur = m0;
      const inBar = evs.filter(e => e.a < m1 && e.a + e.l > m0);
      for (const e of inBar) {
        const st = Math.max(e.a, m0), en = Math.min(e.a + e.l, m1);
        if (st > cur) items.push({ kind: "rest", st: cur, en: st });
        items.push({ kind: "note", st, en, e, tieIn: e.a < m0, tieOut: e.a + e.l > m1 });
        cur = en;
      }
      if (cur < m1) items.push({ kind: "rest", st: cur, en: m1 });
      // 整小節休止
      let layer = "";
      const accState = {};
      if (items.length === 1 && items[0].kind === "rest") {
        const rid = `r-${si}-${m0}-${bar}`;
        layer = `<mRest xml:id="${rid}"/>`;
        map[rid] = { staff: si, part: s.po.idx, rest: true, a: m0, l: bar };
      } else {
        // 產生事件，再依拍子組符槓
        const evOut = [];
        for (const it of items) {
          const segs = splitForBeats((it.st - m0) * to16, (it.en - it.st) * to16, beat16, bar16);
          let pos16 = (it.st - m0) * to16;
          segs.forEach(([n16, dur, dots], k) => {
            const unit = m0 + pos16 / to16;
            if (it.kind === "rest") {
              const rid = `r-${si}-${unit}-${n16 / to16}`;
              map[rid] = { staff: si, part: s.po.idx, rest: true, a: unit, l: n16 / to16 };
              evOut.push({ pos16, n16, dur, xml: `<rest xml:id="${rid}" dur="${dur}"${dots ? ` dots="${dots}"` : ""}/>`, beamable: false });
            } else {
              const e = it.e, nt = e.nt;
              const first = k === 0 && !it.tieIn, last = k === segs.length - 1 && !it.tieOut;
              const tie = (first && last) ? "" : (first ? "i" : (last ? "t" : "m"));
              const low = (nt.c ?? 1) < confLow;
              const cid = `n-${s.po.idx}-${nt.id}-${si}-${unit}`;
              map[cid] = { staff: si, part: s.po.idx, note: nt.id, a: nt.a, l: nt.l, unit };
              const notesXml = e.ps.map((midi, j) => {
                const sp = spell(midi);
                const accKey = sp.step + sp.oct;
                const prev = accKey in accState ? accState[accKey] : sp.keyAlt;
                let accAttr = "";
                if (sp.alt !== prev) {
                  accAttr = ` accid="${sp.alt === 1 ? "s" : sp.alt === -1 ? "f" : "n"}"`;
                  accState[accKey] = sp.alt;
                } else if (sp.alt !== 0) accAttr = ` accid.ges="${sp.alt === 1 ? "s" : "f"}"`;
                const nid = e.ps.length > 1 ? `${cid}-${j}` : cid;
                if (e.ps.length > 1) map[nid] = { ...map[cid], pitch: midi - s.shift };
                const ly = (j === 0 && first && nt.ly && opt.showLyrics !== false && !s.filter)
                  ? `<verse n="1" xml:id="ly-${cid}"><syl>${esc(nt.ly)}</syl></verse>` : "";
                if (ly) map[`ly-${cid}`] = map[cid];
                const att = `xml:id="${nid}" pname="${sp.step}" oct="${sp.oct}"${accAttr}${e.ps.length === 1 ? ` dur="${dur}"${dots ? ` dots="${dots}"` : ""}` : ""}${tie ? ` tie="${tie}"` : ""}${low ? ` color="#d6336c"` : ""}`;
                return ly && e.ps.length === 1 ? `<note ${att}>${ly}</note>` : `<note ${att}/>`;
              });
              const xml = e.ps.length === 1 ? notesXml[0]
                : `<chord xml:id="${cid}" dur="${dur}"${dots ? ` dots="${dots}"` : ""}${low ? ` color="#d6336c"` : ""}>${notesXml.join("")}</chord>`;
              evOut.push({ pos16, n16, dur, xml, beamable: dur >= 8 });
            }
            pos16 += n16;
          });
        }
        // 符槓：同一拍內連續的 8 分 / 16 分
        let i = 0;
        while (i < evOut.length) {
          const ev = evOut[i];
          if (ev.beamable) {
            const beatIdx = Math.floor(ev.pos16 / beat16);
            let j = i;
            while (j + 1 < evOut.length && evOut[j + 1].beamable && Math.floor(evOut[j + 1].pos16 / beat16) === beatIdx) j++;
            if (j > i) {
              layer += `<beam>${evOut.slice(i, j + 1).map(x => x.xml).join("")}</beam>`;
              i = j + 1; continue;
            }
          }
          layer += ev.xml; i++;
        }
      }
      ms += `<staff n="${si + 1}"><layer n="1">${layer}</layer></staff>`;
    }
    // 和弦、段落、速度（標在最上面的譜表）
    if (perStaff.length) {
      if (m === 0 && proj.bpm) extras.push(`<tempo staff="1" tstamp="1" midi.bpm="${Math.round(proj.bpm)}">♩ = ${Math.round(proj.bpm)}</tempo>`);
      if (opt.showSections !== false) for (const sec of (proj.sections || [])) {
        if (sec.a >= m0 && sec.a < m1) extras.push(`<dir xml:id="sec-${sec.a}" staff="1" tstamp="${1 + (sec.a - m0) / g}" place="above"><rend fontweight="bold" fontsize="large">【${esc(sec.label)}】</rend></dir>`);
      }
      if (opt.showChords !== false) for (const ch of (proj.chords || [])) {
        if (ch.a >= m0 && ch.a < m1) {
          const id = `ch-${ch.a}`;
          map[id] = { chord: ch.a };
          extras.push(`<harm xml:id="${id}" staff="1" tstamp="${1 + (ch.a - m0) / g}" place="above">${esc(chordLabel(ch, T, proj))}</harm>`);
        }
      }
    }
    ms += extras.join("") + `</measure>`;
    body += ms;
  }

  const title = opt.title ?? proj.title ?? "";
  const mei = `<?xml version="1.0" encoding="UTF-8"?>
<mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0">
<meiHead><fileDesc><titleStmt><title>${esc(title)}</title></titleStmt><pubStmt/></fileDesc></meiHead>
<music><body><mdiv><score>${sd}<section>${body}</section></score></mdiv></body></music></mei>`;
  return { mei, map, staves, nBars, bar };
}

export function chordLabel(ch, T = 0, proj = null) {
  const key = proj ? ((proj.key + T) % 12 + 12) % 12 : 0;
  const flats = proj ? keyFifths(key, proj.mode) < 0 || key === 5 : true;
  const nm = flats ? ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"] : ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
  const r = ((ch.root + T) % 12 + 12) % 12;
  let s = nm[r] + (ch.q || "").replace("b5", "♭5");
  if (ch.bass != null) s += "/" + nm[((ch.bass + T) % 12 + 12) % 12];
  return s;
}

// 和弦文字 -> {root, q, bass}
export function parseChord(txt, T = 0) {
  const m = String(txt).trim().replace("♭", "b").replace("♯", "#").match(/^([A-Ga-g])([#b]?)([^/]*)(?:\/([A-Ga-g])([#b]?))?$/);
  if (!m) return null;
  const pc = (l, a) => ({ c: 0, d: 2, e: 4, f: 5, g: 7, a: 9, b: 11 }[l.toLowerCase()] + (a === "#" ? 1 : a === "b" ? -1 : 0) + 12) % 12;
  const q = m[3].replace("min", "m").replace("M7", "maj7").replace("Δ", "maj7");
  return { root: (pc(m[1], m[2]) - T + 120) % 12, q, bass: m[4] ? (pc(m[4], m[5]) - T + 120) % 12 : null };
}
