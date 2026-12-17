"""HJ 扒譜 — 視窗主程式"""
import os
import sys

# 視窗版 exe 沒有主控台，先接好輸出，避免套件印東西時當掉
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import json
import queue
import subprocess
import threading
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
        _, files = hj_core.run(str(out / "synth" / "mix.wav"), outdir=str(out / "result"),
                               log=lambda m: print(m, flush=True), pdf=False,
                               separate_on=os.environ.get("HJ_NOSEP") != "1")
        lead = [v for k, v in files.items() if "Trumpet" in k][0]
        s = converter.parse(lead)
        got = [(float(n.getOffsetInHierarchy(s)), n.pitch.midi - 2) for n in s.flatten().notes]
        g0, t0 = got[0][0], truth[0][0]
        G = {(round(o - g0, 2), m) for o, m in got}
        T = {(round(o - t0, 2), m) for o, l, m in truth}
        result = {"ok": True, "truth": len(T), "got": len(G), "correct": len(G & T),
                  "score": round(len(G & T) / len(T), 3), "files": list(files)}
    except Exception:
        result["error"] = traceback.format_exc()
    (out / "selftest.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    logf.close()
    sys.exit(0 if result.get("ok") and result.get("score", 0) >= 0.6 else 1)


# ------------------------------------------------------------------ 視窗
def gui(preset=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class QW:
        def __init__(s, q):
            s.q = q

        def write(s, t):
            if t:
                s.q.put(t)

        def flush(s):
            pass

    class App(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title(f"{APP_NAME} v{VERSION} — 音檔轉五線譜")
            self.geometry("760x640")
            self.minsize(660, 540)
            self.q = queue.Queue()
            self.outdir, self.files, self.running = None, {}, False
            try:
                ttk.Style(self).theme_use("vista")
            except Exception:
                pass
            F = ("Microsoft JhengHei", 10)
            ttk.Style(self).configure("Big.TButton", font=("Microsoft JhengHei", 12, "bold"), padding=8)
            ttk.Style(self).configure(".", font=F)
            pad = dict(padx=10, pady=4)

            top = ttk.Frame(self); top.pack(fill="x", **pad)
            ttk.Label(top, text="音檔：").pack(side="left")
            self.path = tk.StringVar(value=preset or "")
            ttk.Entry(top, textvariable=self.path).pack(side="left", fill="x", expand=True, padx=4)
            ttk.Button(top, text="選檔案…", command=self.pick).pack(side="left")

            opt = ttk.LabelFrame(self, text=" 設定 "); opt.pack(fill="x", **pad)

            def row():
                r = ttk.Frame(opt); r.pack(fill="x", padx=8, pady=3); return r

            r = row()
            ttk.Label(r, text="分樂器：", width=9).pack(side="left")
            self.sep = tk.BooleanVar(value=True)
            ttk.Radiobutton(r, text="AI 自動分樂器（準，較慢）", variable=self.sep, value=True).pack(side="left")
            ttk.Radiobutton(r, text="不分（單一樂器錄音用，快）", variable=self.sep, value=False).pack(side="left", padx=10)

            r = row()
            ttk.Label(r, text="節奏：", width=9).pack(side="left")
            self.grid_v = tk.StringVar(value="2")
            ttk.Radiobutton(r, text="簡化（8分音符，好讀）", variable=self.grid_v, value="2").pack(side="left")
            ttk.Radiobutton(r, text="細（16分音符）", variable=self.grid_v, value="4").pack(side="left", padx=10)

            r = row()
            ttk.Label(r, text="速度 BPM：", width=9).pack(side="left")
            self.bpm = tk.StringVar()
            ttk.Entry(r, textvariable=self.bpm, width=6).pack(side="left")
            ttk.Label(r, text="（空白＝自動跟拍子，自由速度也可以）").pack(side="left")
            ttk.Label(r, text="  拍號：").pack(side="left")
            self.beats = tk.StringVar(value="4/4")
            ttk.Combobox(r, textvariable=self.beats, values=["4/4", "3/4", "2/4"], width=5, state="readonly").pack(side="left")

            r = row()
            ttk.Label(r, text="只扒一段：", width=9).pack(side="left")
            self.start, self.end = tk.StringVar(), tk.StringVar()
            ttk.Entry(r, textvariable=self.start, width=7).pack(side="left")
            ttk.Label(r, text=" 到 ").pack(side="left")
            ttk.Entry(r, textvariable=self.end, width=7).pack(side="left")
            ttk.Label(r, text="（空白＝整首；可打 1:20 或 80）").pack(side="left")

            r = row()
            self.pdf = tk.BooleanVar(value=True)
            ttk.Checkbutton(r, text="順便存 PDF", variable=self.pdf).pack(side="left")

            b = ttk.Frame(self); b.pack(fill="x", **pad)
            self.go = ttk.Button(b, text="▶ 開始扒譜", style="Big.TButton", command=self.start_job)
            self.go.pack(side="left")
            self.b_view = ttk.Button(b, text="看樂譜", command=lambda: self.open_file("樂譜預覽"), state="disabled")
            self.b_view.pack(side="left", padx=6)
            self.b_dir = ttk.Button(b, text="開資料夾", command=self.open_dir, state="disabled")
            self.b_dir.pack(side="left")
            self.pb = ttk.Progressbar(b, mode="indeterminate", length=140)
            self.pb.pack(side="right")

            self.log = tk.Text(self, font=("Consolas", 9), bg="#1e1e1e", fg="#e0e0e0", wrap="word")
            self.log.pack(fill="both", expand=True, padx=10, pady=(4, 10))
            self.say(f"{APP_NAME} v{VERSION}\n"
                     "選音檔 → 開始扒譜，會出：\n"
                     "  ・總譜（全部樂器一起）\n"
                     "  ・分譜：獨奏 B♭ Trumpet（已移調）/ 管樂組 / 吉他 / 鋼琴 / 貝斯\n"
                     "  ・樂譜預覽網頁、PDF、MIDI、分軌音檔\n"
                     "提醒：AI 分不出小號/薩克斯風/長號各自的聲部，整個管樂組會在同一份。\n\n")
            self.after(100, self.pump)
            self.after(1500, self.check_update)

        # ---- 更新
        def check_update(self):
            def work():
                try:
                    import updater
                    r = updater.check()
                    if r:
                        self.q.put(("update", r))
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()

        def ask_update(self, info):
            ver, url, notes = info
            if self.running:
                return
            if messagebox.askyesno(APP_NAME, f"有新版 v{ver}，要現在更新嗎？\n\n{notes[:500]}"):
                self.say(f"\n下載新版 v{ver} 中…（下載完會自動安裝並重開）\n")
                self.pb.start(12)

                def work():
                    import updater
                    try:
                        updater.download_and_install(url, lambda p: None)
                    except Exception as e:
                        self.q.put(f"更新失敗：{e}\n")
                threading.Thread(target=work, daemon=True).start()

        # ---- 工作
        def say(self, s):
            self.log.insert("end", s)
            self.log.see("end")

        def pump(self):
            try:
                while True:
                    s = self.q.get_nowait()
                    if isinstance(s, tuple):
                        if s[0] == "update":
                            self.ask_update(s[1])
                        else:
                            self.finish(*s[1:])
                        continue
                    if "\r" in s:
                        s = s.split("\r")[-1]
                        if not s.strip():
                            continue
                        last = self.log.index("end-1c linestart")
                        if "%|" in self.log.get(last, "end-1c"):
                            self.log.delete(last, "end-1c")
                    self.say(s)
            except queue.Empty:
                pass
            self.after(100, self.pump)

        def pick(self):
            p = filedialog.askopenfilename(title="選音檔", filetypes=AUDIO_TYPES)
            if p:
                self.path.set(p)

        @staticmethod
        def secs(v):
            v = v.strip()
            if not v:
                return None
            if ":" in v:
                m, s = v.split(":", 1)
                return int(m) * 60 + float(s)
            return float(v)

        def start_job(self):
            if self.running:
                return
            p = self.path.get().strip().strip('"')
            if not os.path.isfile(p):
                messagebox.showwarning(APP_NAME, "先選一個音檔喔")
                return
            try:
                bpm = float(self.bpm.get()) if self.bpm.get().strip() else None
                start, end = self.secs(self.start.get()), self.secs(self.end.get())
            except ValueError:
                messagebox.showwarning(APP_NAME, "BPM / 秒數要填數字")
                return
            kw = dict(bpm=bpm, beats=int(self.beats.get()[0]), start=start, end=end,
                      grid=int(self.grid_v.get()), separate_on=self.sep.get(), pdf=self.pdf.get())
            self.running = True
            for w in (self.go, self.b_view, self.b_dir):
                w.config(state="disabled")
            self.pb.start(12)
            self.say(f"\n==== 開始：{os.path.basename(p)} ====\n")
            threading.Thread(target=self.work, args=(p, kw), daemon=True).start()

        def work(self, p, kw):
            old = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = QW(self.q)
            try:
                self.say_q("▶ 載入 AI 模組（第一次比較久）...\n")
                import hj_core
                outdir, files = hj_core.run(p, log=lambda m: self.q.put(m + "\n"), **kw)
                self.q.put(("done", outdir, files, None))
            except Exception as e:
                self.q.put(traceback.format_exc())
                self.q.put(("done", None, {}, str(e)))
            finally:
                sys.stdout, sys.stderr = old

        def say_q(self, s):
            self.q.put(s)

        def finish(self, outdir, files, err):
            self.running = False
            self.pb.stop()
            self.go.config(state="normal")
            if err:
                messagebox.showerror(APP_NAME, f"出錯了：\n{err}\n\n黑框裡有詳細訊息，可以整段複製給 Claude")
                return
            self.outdir, self.files = outdir, files
            self.b_dir.config(state="normal")
            if "樂譜預覽" in files:
                self.b_view.config(state="normal")
                self.open_file("樂譜預覽")
            else:
                self.open_dir()

        def open_file(self, k):
            f = self.files.get(k)
            if f and os.path.exists(f):
                os.startfile(f)

        def open_dir(self):
            if self.outdir:
                os.startfile(self.outdir)

    App().mainloop()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
    else:
        gui(sys.argv[1] if len(sys.argv) > 1 else None)
