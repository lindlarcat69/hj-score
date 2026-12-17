"""模擬 demucs 把獨奏拆一半到吉他、一半到 other"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np, soundfile as sf
import synth, hj_core as h
from check import check
d = "/tmp/hjf3"
paths, truth = synth.make(d)
v = sf.read(paths["vocals"])[0]
sf.write(paths["other"], sf.read(paths["other"])[0] + 0.5 * v + sf.read(paths["piano"])[0], 44100)
sf.write(paths["guitar"], 0.5 * v, 44100)
for k in ("vocals", "piano"):
    sf.write(paths[k], np.zeros_like(v), 44100)
h.separate = lambda mix, wd, log=None: paths
out, files = h.run(os.path.join(d, "mix.wav"), outdir=d + "/out", pdf=False)
lead = [v for k, v in files.items() if "Trumpet" in k][0]
print(json.dumps(check(lead, "/tmp/hjf3b")))
