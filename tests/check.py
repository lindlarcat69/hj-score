import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
from music21 import converter
import synth
def check(xml, d):
    s = converter.parse(xml)
    got = [(float(n.getOffsetInHierarchy(s)), float(n.quarterLength), n.pitch.midi - 2) for n in s.flatten().notes]
    _, truth = synth.make(d)
    import scoring
    return scoring.score([(o, m) for o, l, m in got], [(o, m) for o, l, m in truth])


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1], sys.argv[2])))
