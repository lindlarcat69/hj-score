"""用錄下來的事件重播，測試新介面（不用真的跑 AI）"""
import sys, os, json, time, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import server as S
EV = json.load(open(sys.argv[1], encoding="utf-8"))
SPEED = float(os.environ.get("SPEED", "1"))
def job(inp, opts):
    for k, v in EV:
        if k == "done":
            S.S.files = v["files"]; S.S.outdir = v["outdir"]
        S.S.emit(k, v)
        time.sleep({"progress": 0.5, "notes": 2.8, "stage": 0.6}.get(k, 0.05) / SPEED)
    S.S.running = False
S.job = job
S.launch(open_window=False, port=int(sys.argv[2]))
