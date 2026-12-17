import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core as h
d = "/tmp/hjev"
paths, truth = synth.make(d)
evs = []
def fake_sep(mix, wd, log=None, emit=h._noop):
    for i in range(0, 101, 10):
        emit("progress", {"stage": "separate", "pct": i})
    return paths
h.separate = fake_sep
h.run(os.path.join(d, "mix.wav"), outdir=d + "/out", pdf=False, title="Misty 測試曲",
      emit=lambda k, v: evs.append([k, v]))
json.dump(evs, open("/tmp/events.json", "w", encoding="utf-8"), ensure_ascii=False)
print([(k, len(json.dumps(v))) for k, v in evs])
