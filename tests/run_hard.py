"""難一點的合成曲：前面觀眾雜音、獨奏晚進來、獨奏混在管樂軌。不跑真的分軌（直接給分好的軌）"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core as h, scoring
d = sys.argv[1] if len(sys.argv) > 1 else "/tmp/hard"
lead_stem = sys.argv[2] if len(sys.argv) > 2 else "other"
paths, truth = synth.make(d, intro=6.0, acc_bars=2, lead_stem=lead_stem)
h.separate = lambda mix, wd, log=None, emit=h._noop: dict(paths)
h.run(os.path.join(d, "mix.wav"), outdir=d + "/out", title="hard", log=lambda m: None)
pj = json.load(open(d + "/out/project.json", encoding="utf-8"))
bt = pj["beat_times"]; g = pj["grid"]
import numpy as np
ut = lambda u: float(np.interp(u / g, np.arange(len(bt)), bt))
lead = next(p for p in pj["parts"] if p["id"] == "lead")
r = scoring.score([(n["a"] / g, n["p"][0]) for n in lead["notes"]], [(o, m) for o, l, m in truth])
early = {p["id"]: sum(1 for n in p["notes"] if ut(n["a"]) < 6.3) for p in pj["parts"]}
first_true = synth_first = None
lead_early = sum(1 for n in lead["notes"] if ut(n["a"]) < 6.5 + 8 * 60 / 66 - 0.5)
print(json.dumps({"score": r.get("score"), "n_lead": len(lead["notes"]), "n_truth": len(truth),
                  "notes_in_noise": early, "lead_before_entry": lead_early,
                  "parts": [(p["id"], len(p["notes"]), min([x for n in p["notes"] for x in n["p"]] or [0])) for p in pj["parts"]]}, ensure_ascii=False))
r_ok = (r.get("score") or 0) >= 0.8 and sum(early.values()) == 0 and lead_early == 0
assert r_ok, "hard test failed"
