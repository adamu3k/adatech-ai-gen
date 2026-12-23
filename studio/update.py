"""The Update button: asks GitHub for the newest release, downloads it, checks it, puts it in place and opens the app again."""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

from . import __version__
from .config import BASE, FROZEN, PLATFORM, StudioError, data_dir, http, settings, write_json
from .models import fetch

REPO = "adamu3k/adatech-ai-gen"
PAGE = f"https://github.com/{REPO}/releases"
FILE = {"setup": "windows-setup.exe", "portable": "windows-portable.zip", "linux": "linux.tar.gz", "mac": "mac.zip", "apk": "android.apk"}
STATE = {"phase": "", "progress": 0, "note": "", "error": ""}       # phase: "" | working | restart
_lock = threading.Lock()
_after = None               # what to do once the app has closed


def numbers(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def kind():
    """How this copy was installed decides how it can be renewed."""
    if FROZEN:
        return "setup" if (Path(sys.executable).parent / "unins000.exe").is_file() else "portable"
    if (BASE / ".git").exists() or not (BASE / "start.sh").is_file():
        return "source"
    return "mac" if PLATFORM == "mac" and BASE.parent.name == "Resources" else "linux"


def _saved():
    try:
        v = json.loads((data_dir() / "update.json").read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def read(v):
    """Keep only what is needed from GitHub's answer, and only files from this app's own releases that carry a checksum."""
    version = str(v.get("tag_name", "")).lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise StudioError("GitHub's answer about the newest version can't be read.")
    files = {}
    for a in v.get("assets") or []:
        url, sha = str(a.get("browser_download_url", "")), str(a.get("digest") or "")
        if url.startswith(f"{PAGE}/download/v{version}/") and re.fullmatch(r"sha256:[0-9a-f]{64}", sha):
            files[url.rsplit("/", 1)[1]] = {"url": url, "sha256": sha[7:], "size": a.get("size", 0)}
    return {"version": version, "notes": str(v.get("body") or "")[:6000], "files": files, "at": time.time()}


def check():
    """Ask GitHub now. Nothing about the user or their films is sent."""
    v = read(http(f"https://api.github.com/repos/{REPO}/releases/latest", headers={"User-Agent": "adatech-ai-gen", "Accept": "application/vnd.github+json"}, timeout=20))
    write_json(data_dir() / "update.json", {**_saved(), **v})
    return view()


def view():
    v, k = _saved(), kind()
    latest = v.get("version", "")
    f = (v.get("files") or {}).get(f"Adatech-AI-Gen-{latest}-{FILE.get(k, '')}")
    apk = (v.get("files") or {}).get(f"Adatech-AI-Gen-{latest}-{FILE['apk']}")
    newer = bool(latest) and numbers(latest) > numbers(__version__)
    missed = v.get("trying", "")
    return {"now": __version__, "latest": latest, "newer": newer, "checked": v.get("at", 0), "notes": v.get("notes", "") if newer else "", "kind": k, "page": PAGE + "/latest",
            "can": newer and k in ("setup", "linux", "mac") and bool(f), "size": f["size"] if f else 0, "apk": apk["url"] if apk else "", **STATE,
            "missed": missed if missed and numbers(missed) > numbers(__version__) and not STATE["phase"] else ""}


def brief():
    v = view()
    return {k: v[k] for k in ("latest", "newer", "phase", "progress", "note", "error", "apk")}


def install(close):
    """Download, check, and hand over. close() ends the app; finish() then does the last step."""
    v = view()
    if not v["can"]:
        raise StudioError("This is already the newest version." if not v["newer"] else "This copy can't renew itself. Get the new version from the download page.")
    with _lock:
        if STATE["phase"]:
            return
        STATE.update(phase="working", progress=0, note="Starting the download", error="")
    threading.Thread(target=_work, args=(v, close), name="update", daemon=True).start()


def _work(v, close):
    global _after
    try:
        name = f"Adatech-AI-Gen-{v['latest']}-{FILE[v['kind']]}"
        f, d = _saved()["files"][name], data_dir() / "update"
        shutil.rmtree(d, ignore_errors=True)
        got = fetch(f["url"], d / name, lambda p, t: STATE.update(progress=round(0.9 * p, 3), note=t.replace(name, "version " + v["latest"])), lambda: False, name, f["sha256"])
        STATE.update(progress=0.93, note="Putting it in place")
        if v["kind"] == "setup":
            _after = ("setup", got)
        else:
            unpacked = unpack(got, d / "new", v["latest"])
            swap(unpacked, BASE, v["kind"] == "mac")
            shutil.rmtree(d, ignore_errors=True)
            _after = ("start", BASE / "start.sh")
        write_json(data_dir() / "update.json", {**_saved(), "trying": v["latest"]})
        STATE.update(phase="restart", progress=1, note="The app closes and opens again")
        time.sleep(2.5)                 # let the page read this
        close()
    except Exception as e:              # noqa: BLE001 - the user must hear why, and the old version keeps working
        STATE.update(phase="", error=str(e) or type(e).__name__)


def unpack(archive, to, version):
    """Returns the folder with the new app. Paths that would leave the folder are refused."""
    to.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                if to.resolve() not in (to / i.filename).resolve().parents:
                    raise StudioError("The download holds an unexpected file.")
                f = Path(z.extract(i, to))
                if f.is_file() and i.external_attr >> 16 & 0o100:
                    f.chmod(0o755)
    else:
        with tarfile.open(archive) as t:
            t.extractall(to, filter="data")
    start = next(to.rglob("start.sh"), None)
    new = start.parent if start else to
    init = new / "studio" / "__init__.py"
    if not (new / "app.py").is_file() or not init.is_file() or f'"{version}"' not in init.read_text(encoding="utf-8"):
        raise StudioError("The download isn't the app that was expected.")
    return new


def swap(new, here, mac=False):
    """Put the new app where the old one is. If anything goes wrong the old one goes back."""
    old, near = here.with_name(here.name + ".old"), here.with_name(here.name + ".new")
    try:
        for d in (old, near):
            shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(new, near)          # the download may be on another disk; renaming within one folder can't stop halfway
        here.rename(old)
    except OSError as e:
        shutil.rmtree(near, ignore_errors=True)
        raise StudioError(f"The app's folder can't be changed by this user: {here}. " + ("Move the app to Applications and open it from there." if mac else "Give this user permission to write there.")) from e
    try:
        near.rename(here)
    except OSError:
        old.rename(here)
        raise
    if mac:                                 # the parts outside the app folder: the version Finder shows, and the starter
        top = new.parent.parent
        for n in ("Info.plist", "MacOS/launch", "Resources/icon.icns"):
            if (top / n).is_file():
                shutil.copy2(top / n, here.parent.parent / n)


def finish():
    """Called last, when everything else has stopped."""
    if not _after:
        return
    what, f = _after
    keep = [a for a in sys.argv[1:] if a in ("--server", "--no-open", "--browser", "--allow-internet")]
    if "--port" in sys.argv[1:-1]:
        keep += ["--port", sys.argv[sys.argv.index("--port") + 1]]
    if what == "start":
        os.execv("/bin/sh", ["/bin/sh", str(f), *keep])
    log = data_dir() / "logs" / "update.log"
    log.parent.mkdir(exist_ok=True)         # without this folder the installer stops before it begins
    import ctypes
    ctypes.windll.kernel32.SetDllDirectoryW(None)       # the installer must not load this app's libraries
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
    subprocess.Popen([str(f), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", f"/WAITPID={os.getpid()}", "/RELAUNCH=1",
                      "/ARGS=" + " ".join(keep), f"/LOG={log}"],
                     cwd=str(f.parent), env={**env, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, creationflags=0x00000008 | 0x00000200, close_fds=True)


def tidy():
    """At a start: remove what the last update left behind."""
    shutil.rmtree(BASE.with_name(BASE.name + ".old"), ignore_errors=True) if kind() in ("linux", "mac") else None
    v = _saved()
    if v.get("trying") and numbers(v["trying"]) <= numbers(__version__):
        shutil.rmtree(data_dir() / "update", ignore_errors=True)
        v.pop("trying")
        write_json(data_dir() / "update.json", v)


def watch():
    """Look once a day, so the button can say that something new is there."""
    def go():
        time.sleep(8)
        while True:
            if settings()["check_updates"] and time.time() - _saved().get("at", 0) > 86000:
                try:
                    check()
                except StudioError:
                    pass
            time.sleep(3600)
    threading.Thread(target=go, name="updates", daemon=True).start()
