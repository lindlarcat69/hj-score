import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
import synth, hj_core as h
d = "/tmp/hjtest"
paths, truth = synth.make(d)
h.separate = lambda mix, wd, log=None: paths
out, files = h.run(os.path.join(d, "mix.wav"), outdir="/tmp/hjtest/out", pdf=True)
