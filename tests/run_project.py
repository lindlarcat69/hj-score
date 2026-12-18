import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core as h, project
d = sys.argv[1] if len(sys.argv) > 1 else "/tmp/hjev"
beats = int(sys.argv[2]) if len(sys.argv) > 2 else 0
paths, truth = synth.make(d)
evs = []
def fake_sep(mix, wd, log=None, emit=h._noop):
    return paths
h.separate = fake_sep
h.run(os.path.join(d, "mix.wav"), outdir=d + "/out", title="Misty 測試曲", beats=beats,
      emit=lambda k, v: evs.append([k, v]), log=lambda m: None)
json.dump(evs, open(d + "/events.json", "w", encoding="utf-8"), ensure_ascii=False)
pj = json.load(open(d + "/out/project.json", encoding="utf-8"))
print("meter", pj["beats"], "key", pj["key"], pj["mode"], "bpm", pj["bpm"])
print("chords", [(c["a"], c["root"], c["q"], c["bass"]) for c in pj["chords"]])
print("sections", pj["sections"])
print("parts", [(p["id"], len(p["notes"])) for p in pj["parts"]], "audio", pj["audio"])
print("lead", [(n["a"], n["l"], n["p"], n["c"]) for n in pj["parts"][0]["notes"][:8]])
print("lib", project.library())
