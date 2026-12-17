"""CI：真的 AI 分樂器 + 轉譜，用合成曲驗證獨奏準度"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core
from check import check
d = os.path.abspath("ci_out")
synth.make(os.path.join(d, "synth"))
out, files = hj_core.run(os.path.join(d, "synth", "mix.wav"), outdir=os.path.join(d, "result"), pdf=True)
lead = [v for k, v in files.items() if "Trumpet" in k][0]
r = check(lead, os.path.join(d, "synth2"))
r["files"] = list(files)
print(json.dumps(r, ensure_ascii=False))
open(os.path.join(d, "ci_result.json"), "w", encoding="utf-8").write(json.dumps(r, ensure_ascii=False))
assert r["score"] >= 0.6, r
