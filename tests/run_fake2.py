"""模擬 demucs 把獨奏+鋼琴丟進 other 的情況"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np, soundfile as sf
import synth, hj_core as h
from check import check
d = "/tmp/hjf2"
paths, truth = synth.make(d)
o = sum(sf.read(paths[k])[0] for k in ("vocals", "other", "piano"))
sf.write(paths["other"], o, 44100)
for k in ("vocals", "piano"):
    sf.write(paths[k], np.zeros_like(o), 44100)
h.separate = lambda mix, wd, log=None: paths
out, files = h.run(os.path.join(d, "mix.wav"), outdir=d + "/out", pdf=False)
lead = [v for k, v in files.items() if "Trumpet" in k][0]
print(json.dumps(check(lead, "/tmp/hjf2b")))
