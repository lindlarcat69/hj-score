"""測試用：比對獨奏譜和正解（試多種對齊，取最好）"""


def score(got, truth):
    """got/truth: [(拍位置, midi)]"""
    T = {(round(o, 2), m) for o, m in truth}
    best = 0
    cands = set()
    for g in got[:6]:
        for t in truth[:6]:
            cands.add(round(g[0] - t[0], 2))
    for sh in cands:
        G = {(round(o - sh, 2), m) for o, m in got}
        best = max(best, len(G & T))
    return dict(truth=len(T), got=len(got), correct=best, score=round(best / max(1, len(T)), 3))
