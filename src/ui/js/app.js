import { Editor } from "./editor.js";
import { NOTE_NAMES_FLAT } from "./mei.js";
// 不卡畫面的對話框（瀏覽器內建 confirm/prompt 會讓程式以為視窗關了）
window.uiAsk = (msg, def = null) => new Promise(res => {
  const bg = document.getElementById("dlg"), inp = document.getElementById("dlgIn");
  document.getElementById("dlgMsg").textContent = msg;
  inp.style.display = def === null ? "none" : "block"; inp.value = def ?? "";
  bg.classList.add("show");
  if (def !== null) setTimeout(() => { inp.focus(); inp.select(); }, 30);
  const done = v => { bg.classList.remove("show"); document.removeEventListener("keydown", key, true); res(v); };
  const key = e => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); done(def === null ? true : inp.value); } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(def === null ? false : null); } else e.stopPropagation(); };
  document.addEventListener("keydown", key, true);
  document.getElementById("dlgOk").onclick = () => done(def === null ? true : inp.value);
  document.getElementById("dlgNo").onclick = () => done(def === null ? false : null);
});

const $ = s => document.querySelector(s);
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const PARTS = { lead: ["獨奏", "--lead"], other: ["管樂組", "--other"], guitar: ["吉他", "--guitar"], piano: ["鋼琴", "--piano"], bass: ["貝斯", "--bass"] };
const STEPS = [["download", "下載"], ["load", "讀音檔"], ["separate", "AI 分樂器"], ["transcribe", "抓音符"], ["beat", "對拍子"], ["write", "和弦/段落"], ["lyrics", "歌詞"], ["done", "完成"]];
const opts = { separate: "1", grid: "2", beats: "0", ensemble: "auto" };
let uploaded = {}, es = null, curJob = null, curProject = null, libCache = { items: [], queue: [] };

// ------------------------------------------------------------ 共用
function toast(m, err) { const t = $("#toast"); t.textContent = m; t.className = err ? "err" : ""; t.style.display = "block"; clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 5000); }
function status(h) { $("#status").innerHTML = h; }
function bar(p) { const b = $("#bar"); if (p == null) { b.style.display = "none"; return; } b.style.display = "block"; b.firstElementChild.style.width = p + "%"; }
const logBox = $("#logBox");
function log(t) { logBox.textContent += t + "\n"; if (logBox.textContent.length > 200000) logBox.textContent = logBox.textContent.slice(-150000); logBox.scrollTop = 1e9; }
$("#logBtn").onclick = () => logBox.classList.toggle("show");

// 任何錯誤都秀出來，也寫進紀錄檔
function clientLog(msg) { try { fetch("/api/clientlog", { method: "POST", body: JSON.stringify({ msg: String(msg) }) }); } catch (e) {} }
addEventListener("error", e => { toast("畫面出錯：" + e.message, true); clientLog("error " + e.message + " @" + e.filename + ":" + e.lineno); });
addEventListener("unhandledrejection", e => { toast("出錯：" + (e.reason && e.reason.message || e.reason), true); clientLog("reject " + (e.reason && (e.reason.stack || e.reason.message) || e.reason)); });
clientLog("ui loaded " + navigator.userAgent);

const editor = new Editor($("#ed"), { toast, status });
window.HJ = { editor };

function showView(v) {
  $("#proc").classList.toggle("show", v === "proc");
  $("#ed").classList.toggle("show", v === "ed");
  if (v !== "ed") editor.close();
}

// ------------------------------------------------------------ 彈出視窗
function popToggle(pop, btn, place) {
  const p = $(pop);
  const show = !p.classList.contains("show");
  document.querySelectorAll(".pop").forEach(x => x.classList.remove("show"));
  if (show) {
    p.classList.add("show");
    if (place) { const r = $(btn).getBoundingClientRect(); p.style.left = Math.min(innerWidth - 380, r.left) + "px"; p.style.top = (r.bottom + 6) + "px"; p.style.right = "auto"; }
  }
}
document.addEventListener("click", e => {
  if (!e.target.closest(".pop") && !e.target.closest("[data-pop]")) document.querySelectorAll(".pop").forEach(x => x.classList.remove("show"));
});
[["#gear", "#settings", false], ["#partsBtn", "#partsPop", true], ["#mixBtn", "#mixPop", true], ["#expBtn", "#expPop", true], ["#lyBtn", "#lyPop", true], ["#newBlank", "#blankPop", true]]
  .forEach(([b, p, place]) => { $(b).dataset.pop = 1; $(b).addEventListener("click", e => { e.stopPropagation(); popToggle(p, b, place); }); });

// ------------------------------------------------------------ 版本 / 更新 / 心跳
fetch("/info").then(r => r.json()).then(d => { $("#ver").textContent = "v" + d.version; showUpdate(d.update); });
// 後台關掉了（更新、當掉）→ 不要留一個不會動的視窗
let pingFail = 0;
function ping() {
  fetch("/ping", { cache: "no-store" }).then(() => { pingFail = 0; }).catch(() => {
    if (++pingFail >= 3) {
      document.body.insertAdjacentHTML("beforeend", `<div style="position:fixed;inset:0;background:#000c;z-index:99;display:grid;place-items:center;color:#fff;font-size:20px;text-align:center;line-height:1.8">
        HJ扒譜 的程式已經關掉了（可能是更新好了）<br>這個視窗可以直接關掉，再從桌面打開 HJ扒譜</div>`);
      setTimeout(() => window.close(), 1500);
      clearInterval(pingTimer);
    }
  });
}
const pingTimer = setInterval(ping, 3000); ping();
function showUpdate(u) {
  const e = $("#upd");
  if (!u) { e.style.display = "none"; return; }
  e.style.display = "inline-block";
  if (!u.ready) { e.innerHTML = `新版 v${u.version} 下載中 ${u.pct || 0}%…`; return; }
  e.innerHTML = `新版 v${u.version} 下載好了，關掉程式會自動更新 <button class="btn" style="height:24px;margin-left:6px">現在更新</button>`;
  e.querySelector("button").onclick = async () => {
    const r = await (await fetch("/update", { method: "POST" })).json();
    e.textContent = r.ok ? "安裝新版中，好了會自動打開…" : (r.msg || "還不能更新");
    if (r.ok) setTimeout(() => window.close(), 1200);   // 舊視窗先關掉，裝好會開新的
  };
}
function showGpu(g) {
  const e = $("#gpuSt"), info = $("#gpuInfo");
  document.querySelectorAll("#gpuSeg button").forEach(b => b.classList.toggle("on", (g && g.enabled === false) ? b.dataset.g === "off" : b.dataset.g === "on"));
  if (!g) { e.style.display = "none"; info.textContent = "沒偵測到 NVIDIA 顯卡，用 CPU 分樂器"; return; }
  e.style.display = "inline-block"; e.onclick = null; e.className = "gpust";
  const nm = g.name.replace(/^NVIDIA\s*/i, "").replace(/GeForce\s*/i, "");
  const t = {
    checking: [`偵測到 ${nm}…`, "檢查顯卡中"],
    installing: [`⚡ 下載顯卡加速包 ${g.pct || 0}%`, `偵測到 ${nm}，正在背景下載顯卡加速包（約 3GB，只要一次）。好了以後分樂器會自動用顯卡`],
    ready: [`⚡ 顯卡加速：${nm}`, `分樂器會用 ${nm}，快很多`],
    off: [`顯卡加速關閉`, `偵測到 ${nm}，但你設定不用`],
    unsupported: [`顯卡不能用`, g.msg || ""],
    error: [`⚡ 顯卡加速包沒裝好（點我重試）`, `安裝失敗，先用 CPU。${g.msg || ""}`],
  }[g.state] || ["", ""];
  e.textContent = t[0]; info.textContent = t[1];
  if (g.state === "ready") e.classList.add("on");
  if (g.state === "error") e.onclick = () => fetch("/api/gpu", { method: "POST", body: JSON.stringify({ action: "retry" }) }).then(pollInfo);
  if (g.state === "off" || g.state === "unsupported") e.style.display = "none";
}
document.querySelectorAll("#gpuSeg button").forEach(b => b.onclick = () =>
  fetch("/api/gpu", { method: "POST", body: JSON.stringify({ action: b.dataset.g }) }).then(r => r.json()).then(d => showGpu(d.gpu)));
function pollInfo() { return fetch("/info").then(r => r.json()).then(d => { showUpdate(d.update); showGpu(d.gpu); }).catch(() => {}); }
setInterval(pollInfo, 5000); setTimeout(pollInfo, 1500); setTimeout(pollInfo, 9000);

// ------------------------------------------------------------ 設定
document.querySelectorAll("#settings .seg[data-k]").forEach(seg => seg.querySelectorAll("button").forEach(b => b.onclick = () => {
  seg.querySelectorAll("button").forEach(x => x.classList.remove("on")); b.classList.add("on"); opts[seg.dataset.k] = b.dataset.v;
}));

// ------------------------------------------------------------ 輸入
$("#pick").onclick = async () => {
  const r = await (await fetch("/pick", { method: "POST" })).json();
  if (r.paths && r.paths.length) { $("#inp").value = r.paths.map(p => p.includes(" ") ? `"${p}"` : p).join(" "); }
};
$("#inp").addEventListener("keydown", e => { if (e.key === "Enter") start(); });
let dragN = 0;
addEventListener("dragenter", e => { e.preventDefault(); dragN++; $("#drop").style.display = "grid"; });
addEventListener("dragleave", () => { if (--dragN <= 0) { $("#drop").style.display = "none"; dragN = 0; } });
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", async e => {
  e.preventDefault(); dragN = 0; $("#drop").style.display = "none";
  const t = e.dataTransfer.getData("text"); if (t && /^https?:\/\//.test(t)) { $("#inp").value = ($("#inp").value + " " + t).trim(); return; }
  const fs = [...e.dataTransfer.files]; if (!fs.length) return;
  const got = [];
  for (const f of fs) {
    status(`讀取 <b>${f.name}</b>…`);
    const r = await (await fetch("/upload", { method: "POST", headers: { "X-Name": encodeURIComponent(f.name) }, body: f })).json();
    uploaded[r.path] = f.name; got.push(r.path);
  }
  $("#inp").value = got.map(p => `"${p}"`).join(" ");
  status(`${fs.length} 個檔案準備好了，按「開始扒譜」`);
});
function parseInputs(s) {
  const out = []; const re = /"([^"]+)"|(\S+)/g; let m;
  while ((m = re.exec(s))) out.push(m[1] || m[2]);
  // 每一段都像網址或完整路徑才拆開；不然（路徑裡有空白）整串當一個
  const abs = x => /^(https?:\/\/|[A-Za-z]:[\\/]|\/|\\\\)/.test(x);
  if (out.length > 1 && !s.includes('"') && !out.every(abs)) return [s.trim()];
  return out;
}
$("#go").onclick = () => start();
async function start() {
  const inputs = parseInputs($("#inp").value.trim());
  if (!inputs.length) { toast("先貼網址或選一個檔案喔"); return; }
  const body = { inputs, uploaded, bpm: $("#bpm").value.trim(), start: $("#t0").value.trim(), end: $("#t1").value.trim(),
    beats: +opts.beats, grid: +opts.grid, separate: opts.separate === "1", ensemble: opts.ensemble };
  const go = $("#go"); go.textContent = "送出中…"; go.disabled = true;
  clientLog("start " + JSON.stringify(inputs));
  let d;
  try {
    const r = await fetch("/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const txt = await r.text();
    try { d = JSON.parse(txt); } catch (e) { d = { ok: false, msg: `伺服器回應怪怪的（${r.status}）：${txt.slice(0, 120)}` }; }
  } catch (e) {
    d = { ok: false, msg: "連不到程式後台：" + e.message };
  } finally { go.textContent = "開始扒譜"; go.disabled = false; }
  clientLog("start result " + JSON.stringify(d));
  if (!d.ok) { toast(d.msg || "開始失敗", true); status(`<span style="color:var(--err)">${esc(d.msg || "開始失敗")}</span>`); return; }
  $("#inp").value = ""; uploaded = {};
  toast(inputs.length > 1 ? `${inputs.length} 首加進排隊了，會一首一首做` : "開始扒譜！");
  showView("proc");
  refreshLib();
}

// ------------------------------------------------------------ 歌曲清單
async function refreshLib() {
  libCache = await (await fetch("/api/library")).json();
  const el = $("#lib");
  const stLabel = j => j.status === "waiting" ? "排隊中" : j.status === "error" ? `失敗：${j.msg || ""}` :
    ({ download: "下載中", load: "讀音檔", separate: "AI 分樂器", transcribe: "抓音符", beat: "對拍子", write: "和弦/段落", done: "完成" }[j.stage] || "處理中") + (j.pct != null && j.stage === "separate" ? ` ${Math.round(j.pct)}%` : "");
  const q = libCache.queue.map(j => `<div class="li q ${j.status === "error" ? "err" : ""}" data-job="${j.jid}">
      <div class="t">${esc(j.label)}</div><div class="d">${stLabel(j)}</div>
      ${j.status === "running" ? `<div class="pb"><i style="width:${j.pct || 3}%"></i></div>` : ""}
      ${j.status !== "running" ? `<button class="x" data-cancel="${j.jid}" title="移除">✕</button>` : ""}</div>`).join("");
  const items = libCache.items.map(it => `<div class="li ${it.id === curProject ? "cur" : ""}" data-pid="${it.id}">
      <div class="t">${it.blank ? "✎ " : ""}${esc(it.title)}</div><div class="d">${new Date((it.modified || it.created) * 1000).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</div>
      <button class="x" data-rm="${it.id}" title="從清單移除（檔案不會刪）">✕</button></div>`).join("");
  el.innerHTML = q + (items || `<div class="hint" style="padding:6px">還沒有扒好的歌</div>`);
  el.querySelectorAll("[data-pid]").forEach(d => d.onclick = e => { if (e.target.closest(".x")) return; openProject(d.dataset.pid); });
  el.querySelectorAll("[data-job]").forEach(d => d.onclick = e => { if (e.target.closest(".x")) return; showView("proc"); });
  el.querySelectorAll("[data-rm]").forEach(b => b.onclick = async () => {
    if (!(await uiAsk("從清單移除這首？（電腦裡的檔案不會刪掉）"))) return;
    await fetch("/api/project/remove", { method: "POST", body: JSON.stringify({ id: b.dataset.rm }) });
    if (curProject === b.dataset.rm) { curProject = null; showView("proc"); }
    refreshLib();
  });
  el.querySelectorAll("[data-cancel]").forEach(b => b.onclick = async () => { await fetch("/api/queue/cancel", { method: "POST", body: JSON.stringify({ jid: b.dataset.cancel }) }); refreshLib(); });
}
setInterval(() => { if (libCache.queue.length) refreshLib(); }, 2500);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function openProject(pid, animate = false) {
  curProject = pid;
  showView("ed");
  $("#ed").classList.add("show");
  await editor.open(pid, { animate });
  refreshLib();
}

// ------------------------------------------------------------ 空白樂譜
$("#bkKey").innerHTML = NOTE_NAMES_FLAT.map((n, i) => `<option value="${i}" ${i === 3 ? "selected" : ""}>${n}</option>`).join("");
$("#bkGo").onclick = async () => {
  const preset = {
    tpt: [{ name: "小號", kind: "melody", inst: "bb" }],
    mel: [{ name: "旋律", kind: "melody", inst: "c" }],
    band: [{ name: "小號", kind: "melody", inst: "bb" }, { name: "鋼琴", kind: "piano", inst: "c" }, { name: "貝斯", kind: "bass", inst: "bass" }],
    horns: [{ name: "小號", kind: "melody", inst: "bb" }, { name: "中音薩克斯", kind: "melody", inst: "eb" }, { name: "長號", kind: "melody", inst: "tbn" }],
  }[$("#bkParts").value];
  const d = await (await fetch("/api/blank", { method: "POST", body: JSON.stringify({
    title: $("#bkTitle").value, key: +$("#bkKey").value, mode: $("#bkMode").value, beats: +$("#bkBeats").value,
    bpm: +$("#bkBpm").value || 90, bars: +$("#bkBars").value || 16, parts: preset }) })).json();
  document.querySelectorAll(".pop").forEach(x => x.classList.remove("show"));
  if (d.ok) { await refreshLib(); openProject(d.id); toast("點休止符，按 1~7 就能寫音符；Z X C V B 換時值"); }
};

// ------------------------------------------------------------ 編輯器按鈕
const E = editor;
$("#playBtn").onclick = () => E.player.toggle();
$("#backBtn").onclick = () => E.player.seek(E.player.loop ? E.player.loop[0] : 0);
$("#seek").oninput = e => E.player.seek(e.target.value / 1000 * E.player.dur);
const speeds = [0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 1, 1.1, 1.25, 1.5];
function setSpd(d) { let i = speeds.indexOf(E.player.rate); if (i < 0) i = 7; i = Math.max(0, Math.min(speeds.length - 1, i + d)); E.player.setRate(speeds[i]); $("#spdLbl").textContent = Math.round(speeds[i] * 100) + "%"; }
$("#spdDown").onclick = () => setSpd(-1); $("#spdUp").onclick = () => setSpd(1);
$("#aBtn").onclick = () => E.setA(); $("#bBtn").onclick = () => E.setB(); $("#abBtn").onclick = () => E.clearAB();
$("#modeMix").onclick = () => { E.player.setMode("mix"); E._modeBtns(); };
$("#modeStems").onclick = () => { E.player.setMode("stems"); E._modeBtns(); };
$("#minusOne").onclick = () => E.minusOne();
$("#chkFollow").onchange = e => E.follow = e.target.checked;
$("#trDown").onclick = () => E.setTranspose((E.proj.transpose || 0) - 1);
$("#trUp").onclick = () => E.setTranspose((E.proj.transpose || 0) + 1);
const setView = v => { E.view = v; [["score", "#vScore"], ["chart", "#vChart"], ["curve", "#vCurve"]].forEach(([k, id]) => $(id).classList.toggle("on", k === v)); E.render(); };
$("#vScore").onclick = () => setView("score");
$("#vChart").onclick = () => setView("chart");
$("#vCurve").onclick = () => setView("curve");
$("#chkChords").onchange = e => { E.proj.view.showChords = e.target.checked; E.changed(); };
$("#chkConf").onchange = e => { E.proj.view.showConf = e.target.checked; E.changed(); };
$("#chkLyrics").onchange = e => { E.proj.view.showLyrics = e.target.checked; E.changed(); };
$("#lyAuto").onclick = () => { document.querySelectorAll(".pop").forEach(x => x.classList.remove("show")); E.lyricsAuto(); };
$("#lyFill").onclick = () => { E.lyricsFill($("#lyText").value); document.querySelectorAll(".pop").forEach(x => x.classList.remove("show")); };
$("#lyClear").onclick = () => { E.lyricsClear(); document.querySelectorAll(".pop").forEach(x => x.classList.remove("show")); };
$("#undoBtn").onclick = () => E.doUndo(); $("#redoBtn").onclick = () => E.doRedo();
$("#revertBtn").onclick = () => E.revertAI();
document.querySelectorAll("[data-exp]").forEach(b => b.onclick = () => { document.querySelectorAll(".pop").forEach(x => x.classList.remove("show")); E.exportAs(b.dataset.exp); });
$("#openDir").onclick = () => fetch("/open", { method: "POST", body: JSON.stringify({ project: E.pid, path: "" }) });
document.querySelectorAll("[data-deg]").forEach(b => b.onclick = () => E.setDegree(+b.dataset.deg));
document.querySelectorAll("[data-shift]").forEach(b => b.onclick = () => E.shiftPitch(+b.dataset.shift));
document.querySelectorAll("[data-dur]").forEach(b => b.onclick = () => E.setDuration(+b.dataset.dur));
$("#dotBtn").onclick = () => E.toggleDot();
$("#delBtn").onclick = () => E.del();
$("#splitBtn").onclick = () => E.split(); $("#mergeBtn").onclick = () => E.merge();
$("#lenUp").onclick = () => E.lengthen(1); $("#lenDn").onclick = () => E.lengthen(-1);
$("#chordAdd").onclick = () => E.addChordHere(); $("#secAdd").onclick = () => E.addSectionHere(); $("#barsAdd").onclick = () => E.addBars(4);
$("#playHere").onclick = () => { const n = E.selNote(); const a = n ? n.a : (E.sel && E.sel.rest ? E.sel.a : 0); E.player.seek(E.player.map.unitToTime(a)); E.player.play(); };
$("#chordStrip").addEventListener("click", e => { const d = e.target.closest(".cd"); if (d && E.player) E.player.seek(E.player.map.unitToTime(+d.dataset.a)); });

// ------------------------------------------------------------ 扒譜中的事件
function connect() {
  if (es) es.close();
  es = new EventSource("/events?from=0");
  es.onmessage = m => { const d = JSON.parse(m.data); handle(d.k, d.v); };
  es.onerror = () => { setTimeout(connect, 2000); es.close(); };
}
connect();
refreshLib();

let stepNow = null, stepDone = new Set(), showDl = false;
function drawSteps() {
  const el = $("#steps"); el.innerHTML = "";
  STEPS.filter(([k]) => k !== "download" || showDl).forEach(([k, n], i) => {
    if (i) el.insertAdjacentHTML("beforeend", '<span class="arrow">›</span>');
    const cls = stepDone.has(k) ? "done" : (k === stepNow ? "now" : "");
    el.insertAdjacentHTML("beforeend", `<div class="step ${cls}"><b>${stepDone.has(k) ? "✓" : i + 1}</b>${n}</div>`);
  });
  el.insertAdjacentHTML("beforeend", '<div id="meta"></div>');
}
drawSteps();
function setStep(k) { if (stepNow && stepNow !== k) stepDone.add(stepNow); if (k === "done") STEPS.forEach(s => stepDone.add(s[0])); stepNow = k; drawSteps(); }

function handle(k, v) {
  if (k === "lyrics") { E.onLyricsEvent(v); return; }
  if (k === "job") {
    curJob = v.jid; showDl = /^https?:/.test(v.input || "");
    stepNow = null; stepDone = new Set(); drawSteps();
    roll = []; wave = null; sepPct = 0; drawRoll(); $("#legend").innerHTML = "";
    $("#title").textContent = v.label; $("#sub").textContent = "開始…"; $("#counter").textContent = "";
    $("#empty").style.display = "grid"; $("#empty").innerHTML = '<div><div class="big">♫</div>AI 在聽歌，聽完會自動打開樂譜，邊寫邊給你看</div>';
    logBox.textContent = "";
    if (!$("#ed").classList.contains("show")) showView("proc");
    refreshLib(); return;
  }
  if (k === "log") { log(v); const t = String(v).trim(); if (t.startsWith("▶")) status(t.replace("▶", "").trim()); return; }
  if (k === "stage") {
    setStep(v.stage); bar(null);
    const sub = { download: "下載影片音訊中…", load: "讀取音檔中…", separate: "AI 正在把樂器一個一個分開…", transcribe: "AI 正在聽每個樂器的音…", beat: "對拍子、找調性、判斷拍號…", write: "抓和弦、分段落…", done: "好了 🎉" }[v.stage];
    if (sub) $("#sub").textContent = sub; return;
  }
  if (k === "progress") {
    bar(v.pct);
    if (v.stage === "separate") { sepPct = v.pct; status(`AI 分樂器中 <b>${Math.round(v.pct)}%</b>（CPU 比較慢，泡杯茶）`); drawRoll(); }
    if (v.stage === "download") status(`下載中 <b>${Math.round(v.pct)}%</b>`);
    return;
  }
  if (k === "wave") { wave = v; $("#title").textContent = v.title; drawRoll(); return; }
  if (k === "part") { status(`聽 <b>${v.name}</b> 的音…`); legendOn(v.part); return; }
  if (k === "notes") { addNotes(v.part, v.notes); return; }
  if (k === "beats") { const m = $("#meta"); if (m) m.textContent = `調 ${NOTE_NAMES_FLAT[["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"].indexOf(v.key.replace("m",""))] || v.key}${v.key.endsWith("m") ? "m" : ""}　♩≈${v.bpm}　${v.meter}/4`; return; }
  if (k === "project") { refreshLib().then(() => { if (!$("#ed").classList.contains("show") || curProject == null) openProject(v.id, true); else toast("有一首扒好了，在左邊清單"); }); return; }
  if (k === "done") { bar(null); status(`完成！檔案在 <b>${esc(v.outdir)}</b>`); return; }
  if (k === "error") { bar(null); status(`<span style="color:var(--err)">出錯了：${esc(String(v.msg).split("\n").filter(x => x.trim()).slice(0, 2).join(" "))}</span>（詳細在「紀錄」）`); $("#sub").textContent = "出了點問題"; return; }
  if (k === "jobend") { refreshLib(); return; }
}

// ------------------------------------------------------------ 鋼琴捲軸（扒譜中）
const cv = $("#cv"), ctx = cv.getContext("2d");
let roll = [], wave = null, sepPct = 0, playX = null, rollAnim = null;
function legendOn(part) {
  if (!PARTS[part]) return;
  let e = document.querySelector(`.lg[data-p="${part}"]`);
  if (!e) { e = document.createElement("div"); e.className = "lg"; e.dataset.p = part; e.innerHTML = `<i style="background:${css(PARTS[part][1])}"></i>${PARTS[part][0]}`; $("#legend").appendChild(e); }
  e.classList.add("on");
}
function addNotes(part, notes) {
  legendOn(part);
  const t0 = performance.now(), dur = 2200, maxT = wave ? wave.dur : Math.max(...notes.map(n => n[1]));
  const item = { part, notes, reveal: 0 }; roll.push(item);
  cancelAnimationFrame(rollAnim);
  const step = now => { const p = Math.min(1, (now - t0) / dur); item.reveal = p * maxT; playX = item.reveal; drawRoll(); if (p < 1) rollAnim = requestAnimationFrame(step); else { playX = null; drawRoll(); } };
  rollAnim = requestAnimationFrame(step);
}
function drawRoll() {
  const r = cv.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  if (!r.width) return;
  cv.width = r.width * dpr; cv.height = r.height * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = r.width, H = r.height, KX = 34, top = 30, bot = H - 8;
  ctx.clearRect(0, 0, W, H);
  const all = roll.flatMap(x => x.notes.map(n => n[2]));
  let lo = all.length ? Math.min(...all) - 3 : 36, hi = all.length ? Math.max(...all) + 3 : 90; if (hi - lo < 24) { const c = (hi + lo) / 2; lo = c - 12; hi = c + 12; }
  const dur = wave ? wave.dur : (roll.length ? Math.max(...roll.flatMap(x => x.notes.map(n => n[1]))) : 60);
  const X = t => KX + (t / dur) * (W - KX - 10), Y = p => bot - (p - lo) / (hi - lo) * (bot - top), rh = (bot - top) / (hi - lo);
  for (let p = Math.ceil(lo); p <= hi; p++) {
    const blk = [1, 3, 6, 8, 10].includes(((p % 12) + 12) % 12), y = Y(p);
    ctx.fillStyle = blk ? "#191825" : "#1d1c2a"; ctx.fillRect(KX, y - rh / 2, W - KX, rh);
    ctx.fillStyle = blk ? "#2a2938" : "#d9d7e3"; ctx.fillRect(4, y - rh / 2 + 0.5, KX - 8, Math.max(1, rh - 1));
    if (p % 12 === 0) { ctx.fillStyle = "#6f6d82"; ctx.font = "9px sans-serif"; ctx.fillText("C" + (p / 12 - 1), KX + 3, y + 3); }
  }
  if (wave) {
    const n = wave.env.length, mid = top + (bot - top) / 2;
    for (let i = 0; i < n; i++) {
      const x = KX + i / n * (W - KX - 10), h = wave.env[i] * (bot - top) * 0.42, done = i / n * 100 < sepPct;
      ctx.fillStyle = roll.length ? "#ffffff0a" : (done ? "#ff9f1c55" : "#ffffff16"); ctx.fillRect(x, mid - h, Math.max(1, (W - KX) / n - 0.6), h * 2);
    }
    if (!roll.length && sepPct > 0 && sepPct < 100) { const x = KX + sepPct / 100 * (W - KX - 10); ctx.fillStyle = "#ff9f1c"; ctx.fillRect(x - 1, top, 2, bot - top); }
  }
  const nh = Math.max(3, rh - 1);
  roll.forEach(it => {
    ctx.fillStyle = css((PARTS[it.part] || PARTS.other)[1]);
    it.notes.forEach(([a, b, p]) => { if (a > it.reveal) return; const x = X(a), w = Math.max(2, X(Math.min(b, it.reveal)) - x); ctx.globalAlpha = it.part === "lead" ? 1 : 0.8; ctx.beginPath(); ctx.roundRect(x, Y(p) - nh / 2, w, nh, 2); ctx.fill(); });
  });
  ctx.globalAlpha = 1;
  if (playX != null) { ctx.fillStyle = "#ff4d4d"; ctx.fillRect(X(playX) - 1, top - 6, 2, bot - top + 6); }
}
addEventListener("resize", drawRoll);
drawRoll();
