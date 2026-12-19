# -*- mode: python -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [(os.path.join(ROOT, "models"), "models"), (os.path.join(ROOT, "src", "ui"), "ui"),
         (os.path.join(ROOT, "src", "gpu_worker.py"), ".")]
datas += collect_data_files("librosa")
datas += collect_data_files("verovio")
datas += collect_data_files("demucs")
datas += collect_data_files("imageio_ffmpeg", include_py_files=False)
datas += collect_data_files("faster_whisper") + collect_data_files("opencc")
datas += [d for d in collect_data_files("basic_pitch") if "nmp.onnx" in d[0] or not "saved_models" in d[0]]
datas += [d for d in collect_data_files("music21") if os.sep + "corpus" + os.sep not in d[0]]
binaries = collect_dynamic_libs("imageio_ffmpeg") + collect_dynamic_libs("verovio") + collect_dynamic_libs("ctranslate2")
hidden = (collect_submodules("music21")
          + collect_submodules("demucs") + collect_submodules("basic_pitch")
          + collect_submodules("yt_dlp") + ["server", "ytdl", "updater", "scoring", "synth", "analysis", "project", "lyrics", "gpu"]
          + collect_submodules("faster_whisper") + collect_submodules("opencc") + ["ctranslate2", "tokenizers"]
          + ["sklearn.utils._typedefs", "scipy.special._cdflib", "resampy", "mir_eval", "pretty_midi"])

a = Analysis([os.path.join(ROOT, "src", "main.py")],
             pathex=[os.path.join(ROOT, "src")],
             datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tensorflow", "tflite_runtime", "coremltools", "matplotlib.tests", "IPython",
                       "jupyter", "notebook", "pytest", "torch.utils.tensorboard", "torchvision"],
             noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="HJScore", console=False,
          icon=os.path.join(ROOT, "build", "icon.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="HJScore", upx=False)
