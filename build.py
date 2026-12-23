"""Builds the Windows installer and the portable zip into ./release.   python build.py [--iscc PATH]

Needs: pip install -r requirements.txt pyinstaller, and Inno Setup for the installer.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from studio import APP_NAME, __version__
from studio.services import SEVENZIP

ROOT = Path(__file__).resolve().parent
BIN, OUT = ROOT / "bin", ROOT / "release"
FFMPEG = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip"

MUST_HAVE = ("bin/ffmpeg.exe", "bin/ffprobe.exe", "tools/7zr.exe", "web/index.html", "web/app.js", "web/app.css")


def get_ffmpeg():
    if all((BIN / f"{t}.exe").is_file() for t in ("ffmpeg", "ffprobe")):
        return
    BIN.mkdir(exist_ok=True)
    z = ROOT / "build" / "ffmpeg.zip"
    z.parent.mkdir(exist_ok=True)
    print("Downloading ffmpeg", flush=True)
    urllib.request.urlretrieve(FFMPEG, z)
    with zipfile.ZipFile(z) as f:
        for n in f.namelist():
            if "/bin/" in n and n.endswith((".exe", ".dll")) and "ffplay" not in n:
                (BIN / n.rsplit("/", 1)[1]).write_bytes(f.read(n))
    z.unlink()


def get_7zr():
    """ComfyUI comes as a .7z file; without this the app can't unpack it."""
    f = ROOT / "tools" / "7zr.exe"
    if not f.is_file():
        f.parent.mkdir(exist_ok=True)
        urllib.request.urlretrieve(SEVENZIP[0], f)
    if hashlib.sha256(f.read_bytes()).hexdigest() != SEVENZIP[1]:
        sys.exit("tools/7zr.exe isn't the expected file.")


def find_iscc():
    for d in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
        for f in Path(d).glob("Inno Setup */ISCC.exe") if d else ():
            return f
    return shutil.which("iscc")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iscc", help="path to Inno Setup's ISCC.exe")
    ap.add_argument("--only", choices=("app", "zip", "setup"), help="do one step")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    dist, name = ROOT / "dist" / APP_NAME, f"Adatech-AI-Gen-{__version__}-windows"
    if a.only in (None, "app"):
        get_ffmpeg()
        get_7zr()
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "app.spec")], cwd=ROOT, check=True)
    lost = [n for n in MUST_HAVE if not (dist / "_internal" / n).is_file()]
    if lost:
        sys.exit("The built app is incomplete: " + ", ".join(lost))
    if a.only in (None, "zip"):
        with zipfile.ZipFile(OUT / f"{name}-portable.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in sorted(dist.rglob("*")):
                if f.is_file():
                    z.write(f, Path(APP_NAME) / f.relative_to(dist))
    if a.only in (None, "setup"):
        iscc = a.iscc or find_iscc()
        if not iscc:
            sys.exit("Inno Setup wasn't found. Get it from jrsoftware.org, or pass --iscc.")
        subprocess.run([str(iscc), "/Qp", f"/DAppVersion={__version__}", f"/DSourceDir={dist}", f"/DOutputDir={OUT}", f"/DOutputName={name}-setup",
                        str(ROOT / "packaging" / "installer.iss")], check=True)
    files = sorted(p for p in OUT.iterdir() if p.suffix in (".exe", ".zip"))
    (OUT / "SHA256SUMS.txt").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files), encoding="ascii", newline="\n")
    for p in files:
        print(f"{p.name}  {p.stat().st_size / 2**20:.0f} MB")


if __name__ == "__main__":
    main()
