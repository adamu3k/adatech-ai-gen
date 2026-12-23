# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe. Run through build.py, which first puts ffmpeg and ffprobe in ./bin.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

NAME = "Adatech AI Gen"
ROOT = Path(SPECPATH)
binaries = []
datas = [(str(ROOT / "bin"), "bin"), (str(ROOT / "web"), "web"), (str(ROOT / "tools"), "tools"), (str(ROOT / "THIRD_PARTY.md"), "."), (str(ROOT / "LICENSE"), ".")]
hidden = ["clr", "segno"]
for pkg in ("segno", "onnxruntime", "webview", "kokoro_onnx", "espeakng_loader", "phonemizer", "language_tags"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d; binaries += b; hidden += h
a = Analysis(["app.py"], pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["matplotlib", "tkinter", "_tkinter", "torch", "PyQt5", "PyQt6", "PySide2", "PySide6", "playwright", "PIL", "pytest"])
FF = {f.name for f in (ROOT / "bin").iterdir()}
a.binaries = [b for b in a.binaries if b[0] not in FF]          # PyInstaller copies ffmpeg's libraries a second time
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=NAME, console=False, upx=False, icon=str(ROOT / "assets" / "icon.ico"))
COLLECT(exe, a.binaries, a.datas, upx=False, name=NAME)
