import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
from music21 import converter
import synth
def check(xml, d):
    s = converter.parse(xml)
    got = [(float(n.getOffsetInHierarchy(s)), float(n.quarterLength), n.pitch.midi - 2) for n in s.flatten().notes]
    _, truth = synth.make(d)
    g0, t0 = got[0][0], truth[0][0]
    G = {(round(o - g0, 2), m) for o, l, m in got}
    T = {(round(o - t0, 2), m) for o, l, m in truth}
    hit = len(G & T)
    return dict(truth=len(T), got=len(G), correct=hit, score=round(hit / len(T), 3))
if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1], sys.argv[2])))
