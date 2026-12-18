"""CI：真的 AI 分樂器 + 轉譜，用合成曲驗證獨奏準度"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core, scoring
d = os.path.abspath("ci_out")
paths, truth = synth.make(os.path.join(d, "synth"))
out, files = hj_core.run(os.path.join(d, "synth", "mix.wav"), outdir=os.path.join(d, "result"))
proj = json.load(open(os.path.join(out, "project.json"), encoding="utf-8"))
lead = next(p for p in proj["parts"] if p["id"] == "lead")
g = proj["grid"]
r = scoring.score([(n["a"] / g, n["p"][0]) for n in lead["notes"]], [(o, m) for o, l, m in truth])
r.update(meter=proj["beats"], chords=[(c["a"], c["root"], c["q"]) for c in proj["chords"]],
         parts=[p["id"] for p in proj["parts"]], audio=list(proj["audio"]))
print(json.dumps(r, ensure_ascii=False))
open(os.path.join(d, "ci_result.json"), "w", encoding="utf-8").write(json.dumps(r, ensure_ascii=False))
assert r["score"] >= 0.6, r
