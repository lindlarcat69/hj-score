"""在「顯卡加速包」的 Python 裡跑：分樂器（htdemucs_6s）
用法：python gpu_worker.py mix.npy 輸出資料夾 模型資料夾 cuda|cpu
輸出：PCT xx.x（進度）、INFO 文字、RESULT {json}"""
import json
import os
import sys

import numpy as np
import soundfile as sf
import torch
from demucs.apply import apply_model
from demucs.pretrained import get_model


def main():
    src, out, model_dir, device = sys.argv[1:5]
    if device == "cuda" and not torch.cuda.is_available():
        print("INFO 顯卡不能用（CUDA 沒有啟動）", flush=True)
        sys.exit(3)
    if device == "cuda":
        print(f"INFO 用顯卡：{torch.cuda.get_device_name(0)}", flush=True)
    from pathlib import Path
    md = Path(model_dir)
    model = get_model("htdemucs_6s", repo=md) if (md / "htdemucs_6s.yaml").exists() else get_model("htdemucs_6s")
    model.eval()
    mix = np.load(src)
    wav = torch.from_numpy(mix)
    ref = wav.mean(0)
    mu, sd = ref.mean(), ref.std() + 1e-8
    wav = (wav - mu) / sd
    total = mix.shape[1]
    nbag = len(getattr(model, "models", [model]))
    torch.manual_seed(0)

    def cb(d):
        if d.get("state") == "end":
            frac = (d.get("model_idx_in_bag", 0) + min(1.0, (d.get("segment_offset", 0) + 44100 * 8) / total)) / nbag
            print(f"PCT {min(frac, 1.0) * 100:.1f}", flush=True)

    with torch.no_grad():
        res = apply_model(model, wav[None], device=device, shifts=1, split=True, overlap=0.25,
                          progress=False, callback=cb)[0]
    res = (res * sd + mu).cpu()
    zh = {"vocals": "主旋律", "drums": "鼓", "bass": "貝斯", "guitar": "吉他", "piano": "鋼琴", "other": "管樂其他"}
    paths = {}
    for name, s in zip(model.sources, res):
        p = os.path.join(out, f"{zh.get(name, name)}.wav")
        sf.write(p, s.numpy().T, 44100)
        paths[name] = p
    print("RESULT " + json.dumps(paths, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
