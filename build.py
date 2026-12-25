"""Builds the Windows installer, the portable zip, and the Mac and Linux packages into ./release.   python build.py [--iscc PATH]

Needs: pip install -r requirements.txt pyinstaller, and Inno Setup for the installer.
"""
import argparse
import hashlib
import io
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

from studio import APP_NAME, __version__
from studio.services import SEVENZIP

ROOT = Path(__file__).resolve().parent
BIN, OUT = ROOT / "bin", ROOT / "release"
FFMPEG = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip"

MUST_HAVE = ("bin/ffmpeg.exe", "bin/ffprobe.exe", "tools/7zr.exe", "web/index.html", "web/app.js", "web/app.css", "web/stories.json", "web/login.html", "web/samples", "web/samples/guide/short.mp4", "web/deck.zip", "segno")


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


def sources():
    """(name, bytes) of what Mac and Linux run. They bring no Python of their own; start.sh fetches it once."""
    for f in [ROOT / n for n in ("app.py", "requirements.txt", "LICENSE", "THIRD_PARTY.md", "README.md")] + sorted((ROOT / "studio").rglob("*.py")) + sorted(f for f in (ROOT / "web").rglob("*") if f.is_file()):
        b = f.read_bytes()
        yield f.relative_to(ROOT).as_posix(), b if f.suffix in (".png", ".webp", ".mp4", ".wav", ".zip") else b.replace(b"\r\n", b"\n")
    yield "start.sh", (ROOT / "packaging/unix/start.sh").read_bytes().replace(b"\r\n", b"\n")


def linux():
    with tarfile.open(OUT / f"Adatech-AI-Gen-{__version__}-linux.tar.gz", "w:gz") as t:
        for name, b in [*sources(), ("adatech-ai-gen.service", (ROOT / "packaging/unix/adatech-ai-gen.service").read_bytes().replace(b"\r\n", b"\n"))]:
            i = tarfile.TarInfo("Adatech-AI-Gen/" + name)
            i.size, i.mode, i.mtime = len(b), 0o755 if name.endswith(".sh") else 0o644, int(time.time())
            t.addfile(i, io.BytesIO(b))


def mac():
    """An app folder a Mac can open. It has no Apple signature, so the first time it must be allowed in System Settings."""
    from PIL import Image
    icon = io.BytesIO()
    Image.open(ROOT / "web" / "icon-512.png").save(icon, "ICNS")
    plist = {"CFBundleName": APP_NAME, "CFBundleDisplayName": APP_NAME, "CFBundleIdentifier": "io.github.adamu3k.adatech-ai-gen", "CFBundleVersion": __version__,
             "CFBundleShortVersionString": __version__, "CFBundleExecutable": "launch", "CFBundleIconFile": "icon", "CFBundlePackageType": "APPL",
             "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True, "LSArchitecturePriority": ["arm64"]}
    top = f"{APP_NAME}.app/Contents/"
    with zipfile.ZipFile(OUT / f"Adatech-AI-Gen-{__version__}-mac.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name, b in [("Info.plist", plistlib.dumps(plist)), ("Resources/icon.icns", icon.getvalue()), ("MacOS/launch", (ROOT / "packaging/mac/launch").read_bytes().replace(b"\r\n", b"\n")),
                        *(("Resources/app/" + n, b) for n, b in sources())]:
            i = zipfile.ZipInfo(top + name, time.localtime()[:6])
            i.create_system, i.compress_type = 3, zipfile.ZIP_DEFLATED           # as made on Unix, so it stays runnable
            i.external_attr = (0o100755 if name.endswith((".sh", "/launch")) else 0o100644) << 16
            z.writestr(i, b)


def find_iscc():
    for d in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
        for f in Path(d).glob("Inno Setup */ISCC.exe") if d else ():
            return f
    return shutil.which("iscc")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iscc", help="path to Inno Setup's ISCC.exe")
    ap.add_argument("--only", choices=("app", "zip", "setup", "unix", "sums"), help="do one step")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    dist, name = ROOT / "dist" / APP_NAME, f"Adatech-AI-Gen-{__version__}-windows"
    if a.only in (None, "unix"):
        linux()
        mac()
    if a.only in (None, "app"):
        get_ffmpeg()
        get_7zr()
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "app.spec")], cwd=ROOT, check=True)
    lost = [n for n in MUST_HAVE if not (dist / "_internal" / n).exists()]
    if lost and a.only not in ("unix", "sums"):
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
    if a.only not in (None, "sums"):        # steps may run side by side; count the files when all are done
        return
    files = sorted(p for p in OUT.iterdir() if p.suffix in (".exe", ".zip", ".gz", ".apk") and __version__ in p.name)
    (OUT / "SHA256SUMS.txt").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files), encoding="ascii", newline="\n")
    for p in files:
        print(f"{p.name}  {p.stat().st_size / 2**20:.0f} MB")


if __name__ == "__main__":
    main()
