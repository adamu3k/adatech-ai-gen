"""The engines that work behind the window: FreeVideo, ComfyUI and Ollama.

They are installed into one folder, started without any window of their own when a job needs them, and stopped with the app.
Versions are fixed, and checked by SHA-256, so a change made elsewhere can't break a film here.
"""
import ctypes
import json
import os
import platform
import re
import shutil
import socket
import signal
import subprocess
import tarfile
import threading
import time
import zipfile
from pathlib import Path

from . import hardware, llm, models, voice
from .config import BASE, NO_WINDOW, PLATFORM, Cancelled, StudioError, Unreachable, data_dir, fat32, save_settings, settings
from .engines import comfy, freevideo, vulkan
from .models import fetch

FV_COMMIT = "c76e224e12ef01ef78be963da2d55932f5675609"          # release 0.7.6
FV_ZIP = f"https://github.com/FlashML-org/FreeVideo/archive/{FV_COMMIT}.zip"
COMFY = "https://github.com/Comfy-Org/ComfyUI/releases/download/v0.49.0/"
COMFY_FILES = {"new": ("ComfyUI_windows_portable_nvidia.7z", "e9b0c0ca2cb171082f814489e106e377aaa20034aa3a9acb3ffd32667e95405d"),
               "old": ("ComfyUI_windows_portable_nvidia_cu126.7z", "5ee30187506bd2414dc83d8cc5d48002aa91b93d04f2bba8a2a40df2339ffc9c"),
               "amd": ("ComfyUI_windows_portable_amd.7z", "3bc31e33469ad9872cda1b7bd1be7ee05f462135dc1014ca5217dcad5f8e4cef"),
               "intel": ("ComfyUI_windows_portable_intel.7z", "93844b395fbb93b2c13473634c15ebcffcbc29302cc4fb217543922c355ff68c")}
COMFY_ZIP = ("https://github.com/Comfy-Org/ComfyUI/archive/refs/tags/v0.49.0.zip", "3829385cb48a0b4c297dbdc2e0421bd62372631a1912521eb08e111e4f58ccad")
TORCH = {"new": "cu130", "old": "cu126"}        # Linux: PyTorch 2.14.1 for this card's CUDA; cu126 is the last one for GTX 10-series and Tesla P cards
UV = ("https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz", "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9")
OLLAMA_UNIX = {"mac": ("https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-darwin.tgz", "156f23311c9c6fe4c103f9f8dcbb9333856993d670991ab77205cfe23eadd988"),
               "linux": ("https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-linux-amd64.tar.zst", "48dae470e2cf4a5d42d36dcf8a9364facef4bd277bf2a7a5e7518a9991d4ef99")}
OLLAMA = ("https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-windows-amd64.zip",
          "200af8fb0c11526e1f35fff6302edd18908e571da77d30a228eeed49a73b0ec1")
OLLAMA_AMD = ("https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-windows-amd64-rocm.zip",
              "454aafac3ede86b169ba262ca9e845991fd2e3830cfe83e3e7e54f5902dca9bf")
_SD = "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1288-addada6/sd-master-addada6-bin-"
SDCPP = {"windows": (_SD + "win-vulkan-x64.zip", "0dcd9653125f842912ee925caa1b2f483f1494934fcc5aff9709dcedc55032a0"),
         "mac": (_SD + "Darwin-macOS-26.7.3-arm64.zip", "5c29133fd825abe38eb6056925bf39303934089e600e82925a3e6732915a03cf"),
         "linux": (_SD + "Linux-Ubuntu-24.04-x86_64-vulkan.zip", "c2eec01e4a797e1c1d07d6cf14f020d012c68f7ecfa1211835f2eb4050bae503")}
SEVENZIP = ("https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe", "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc")
LICENSES = [["MiniMax H3 community licence", "https://huggingface.co/OpenVDN/vdn-minimax-h3/blob/751739ee5b9e3ac802dca5d5111075fdaeb47885/LICENSE"],
            ["NVIDIA CUDA licence", "https://docs.nvidia.com/cuda/eula/index.html"]]

_lock = threading.RLock()
_running = {}           # name -> Popen
_job = None


def engines_dir():
    p = settings()["engines_dir"]
    d = Path(p) if p else data_dir() / "engines"
    if lost():
        return d                # nothing is found there, so nothing looks installed until the disk is back
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise StudioError(f"The engines folder can't be used: {d}. Choose another one in Setup.") from None
    return d


def lost():
    """The disk with the engines isn't plugged in: 'D:', or nothing when all is well."""
    p = settings()["engines_dir"]
    root = Path(p).anchor if p else ""
    return root.rstrip("\\") if root and not os.path.exists(root) else ""


def ollama_models_dir():
    """Where the Ollama that answers keeps its models."""
    ours_ = _running.get("ollama")
    return engines_dir() / "Ollama-models" if ours_ and ours_.poll() is None else Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def logs():
    d = data_dir() / "logs"
    d.mkdir(exist_ok=True)
    return d


# ---- processes: hidden, and never left behind -------------------------------------------------------------------

def _tie(proc):
    """Windows ends every engine when this app ends, even after a crash."""
    global _job
    if os.name != "nt":
        with _lock, (data_dir() / "engines.pid").open("a") as f:
            f.write(f"{proc.pid}\n")
        return
    k = ctypes.windll.kernel32
    k.CreateJobObjectW.restype = ctypes.c_void_p
    if _job is None:
        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", ctypes.c_uint32), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("e", ctypes.c_uint32), ("f", ctypes.c_size_t), ("g", ctypes.c_uint32), ("h", ctypes.c_uint32)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]
        _job = k.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x2000           # kill on close
        k.SetInformationJobObject(ctypes.c_void_p(_job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k.AssignProcessToJobObject(ctypes.c_void_p(_job), ctypes.c_void_p(int(proc._handle)))


def sweep():
    """Mac and Linux: end engines that were left behind when the app was killed, or they would keep the graphics card."""
    f = data_dir() / "engines.pid"
    if os.name == "nt" or not f.is_file():
        return
    for pid in {int(x) for x in f.read_text().split() if x.isdigit()}:
        try:
            args = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True).stdout
            if str(engines_dir()) in args:          # the number may belong to another program by now
                os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    f.unlink(missing_ok=True)


def _spawn(cmd, cwd, env=None, log=None, **kw):
    out = open(log, "ab") if log else kw.pop("stdout", subprocess.DEVNULL)
    try:
        p = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd), env={**os.environ, **(env or {})}, stdout=out,
                             stderr=subprocess.STDOUT, creationflags=NO_WINDOW, start_new_session=os.name != "nt", **kw)
    finally:
        if log:
            out.close()
    _tie(p)
    return p


def _kill(p):
    if p.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        else:                           # it and everything it started
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            pass


def _port(first):
    for port in range(first, first + 40):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise StudioError("No free network port was found on this computer.")


def tail(path, n=12):
    try:
        text = Path(path).read_bytes()[-6000:].decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join([ln for ln in text.splitlines() if ln.strip()][-n:])


def stop(name):
    with _lock:
        p = _running.pop(name, None)
    if not p:
        return
    if p.stdin:                 # FreeVideo's helper closes its own workers when we hang up
        try:
            p.stdin.close()
            p.wait(12)
        except (OSError, subprocess.TimeoutExpired):
            pass
    _kill(p)


def ours(name):
    p = _running.get(name)
    return bool(p and p.poll() is None)


def stop_all():
    for name in list(_running):
        stop(name)


# ---- where things are -------------------------------------------------------------------------------------------

def fv_root():
    """Our own FreeVideo, or one the user already set up themselves."""
    own = engines_dir() / "FreeVideo"
    if not _ready(own) and os.name == "nt":
        theirs = Path(os.environ.get("LOCALAPPDATA", "")) / "FreeVideo"
        if _ready(theirs):
            return theirs
    return own


def _ready(root):
    try:
        return bool(json.loads((root / "machine.json").read_text(encoding="utf-8")).get("ready"))
    except (OSError, ValueError, AttributeError):
        return False


def fv_source():
    return engines_dir() / f"FreeVideo-source-{FV_COMMIT[:8]}"


def fv_installed():
    return _ready(fv_root())


def comfy_root():
    p = settings()["comfy_dir"]
    for c in ([Path(p), Path(p) / "ComfyUI"] if p else []) + [engines_dir() / "ComfyUI" / "ComfyUI_windows_portable" / "ComfyUI", engines_dir() / "ComfyUI" / "ComfyUI-0.49.0"]:
        if (c / "main.py").is_file():
            return c
    return None


def _comfy_python(root):
    for c in (root.parent / "python_embeded" / "python.exe", root / ".venv" / "Scripts" / "python.exe", root / "venv" / "Scripts" / "python.exe",
              root / ".venv" / "bin" / "python", root / "venv" / "bin" / "python"):
        if c.is_file():
            return c
    return None


def comfy_installed():
    root = comfy_root()
    return bool(root and _comfy_python(root))


def pack_ready(key):
    return next(p for p in models.pack_status() if p["id"] == key)["ready"]


def vulkan_installed():
    return vulkan.exe().is_file() and all(vulkan.model(f).is_file() for f, _, _ in models.VULKAN)


def klein_ready():
    return pack_ready("klein")


def clips_ready():
    """Whether anything here can already make AI clips."""
    s = settings()
    return fv_installed() or vulkan_installed() or bool(freevideo.status().get("running")) or (comfy_installed() and (pack_ready("ltx") or pack_ready("fasth3"))) \
        or (s["comfy_video_model"] == "custom" and bool(s["comfy_video_workflow"]))


def comfy_build(gpu):
    if gpu and gpu.get("vendor") in ("amd", "intel") and gpu.get("tier") == "comfy":
        return gpu["vendor"]
    return "new" if gpu and gpu["compute"] >= 7.5 else "old"


def ollama_exe():
    own = engines_dir() / "Ollama"
    for c in (own / "ollama.exe", own / "bin" / "ollama", own / "ollama", Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"):
        if c.is_file():
            return c
    found = shutil.which("ollama")
    return Path(found) if found else None


# ---- starting ---------------------------------------------------------------------------------------------------

FV_HOST = r'''"""Runs FreeVideo without its window for Adatech AI Gen. Ends when the app closes its input."""
import json, os, sys, threading, time
from pathlib import Path
source, engine, files, port = sys.argv[1:5]
sys.path.insert(0, source)
from freevideo_engine import installed_files
from freevideo_engine.comfy_launcher_runtime import Controller
Controller.ensure_shortcut = lambda self: None          # the app is the only icon the user needs
def say(**v): print("ADATECH " + json.dumps(v), flush=True)
if installed_files.recorded(engine) is None:
    installed_files.record(files, source, engine)
control = Controller(Path(source))
def hang_up():
    sys.stdin.read()
    try: control.close()
    finally: os._exit(0)
threading.Thread(target=hang_up, daemon=True).start()
found = installed_files.recorded(engine)
machine = json.loads((Path(engine) / "machine.json").read_text(encoding="utf-8"))
row = dict(root=found["files"], engine=engine, source=found["source"], python=machine.get("python"), url="http://127.0.0.1:" + port)
try:
    if not control.restore({"installation": row}):
        raise RuntimeError("This FreeVideo installation is incomplete. Run Setup again; downloaded files are kept.")
    control._connect()
    state = control.state
    if state.get("status") != "open":
        raise RuntimeError(str(state.get("error") or "FreeVideo did not open."))
    say(url=state["url"])
except BaseException as error:
    say(error=str(error)); control.close(); sys.exit(1)
while control.server is None or control.server.poll() is None:
    time.sleep(1)
say(error="FreeVideo stopped."); sys.exit(1)
'''


def _wait(name, up, log, ctx, text, limit):
    began = time.time()
    while True:
        if ctx.cancelled():
            raise Cancelled()
        if up():
            return
        p = _running.get(name)
        if p is None or p.poll() is not None:
            _running.pop(name, None)
            raise Unreachable(f"{text} didn't start. {_reason(log)}")
        if time.time() - began > limit:
            stop(name)
            raise Unreachable(f"{text} took too long to start. {_reason(log)}")
        ctx.progress(None, f"Starting {text}")
        time.sleep(1.5)


def _reason(log):
    for ln in reversed(tail(log, 40).splitlines()):
        if ln.startswith("ADATECH "):
            return json.loads(ln[8:]).get("error", "")[:700]
    return tail(log, 3)[:700]


def _fresh_log(name):
    f = logs() / f"{name}.log"
    if f.exists():
        try:
            f.replace(f.with_suffix(".old.log"))
        except OSError:
            pass
    return f


class Quiet:
    """Stands in for a job when there is nobody to report to."""
    def cancelled(self):
        return False

    def progress(self, *a):
        pass


def start_freevideo(ctx=Quiet()):
    with _lock:
        if freevideo.status().get("running"):
            return
        root = fv_root()
        if not _ready(root):
            raise StudioError("The video engine isn't installed. Open Setup and install it.")
        if "freevideo" not in _running:
            source = _fv_record(root) or fv_source()
            if not (source / "freevideo_engine").is_dir():
                raise StudioError("Part of the video engine is missing. Open Setup and install it again; downloads are kept.")
            python = json.loads((root / "machine.json").read_text(encoding="utf-8"))["python"]
            host = data_dir() / "fv_host.py"
            host.write_text(FV_HOST, encoding="utf-8")
            port = _port(8590)
            log = _fresh_log("freevideo")
            _running["freevideo"] = _spawn(
                [python, "-B", "-X", "utf8", host, source, root, engines_dir() / "FreeVideo-files", port], root,
                {"FREEVIDEO_HOME": str(root), "FREEVIDEO_NO_BROWSER": "1", "PYTHONUTF8": "1", **hardware.card_env()}, log, stdin=subprocess.PIPE)
    log = logs() / "freevideo.log"

    def up():
        for ln in tail(log, 40).splitlines():
            if ln.startswith("ADATECH ") and "url" in (v := json.loads(ln[8:])):
                save_settings({"freevideo_url": "/".join(v["url"].split("/")[:3])})
        return freevideo.status().get("running")
    _wait("freevideo", up, log, ctx, "the video engine", 900)


def _fv_record(root):
    try:
        v = json.loads(next((root / "launcher").glob("install*.json")).read_text(encoding="utf-8"))
        return Path(v["source"])
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        return None


def start_comfy(ctx=Quiet()):
    with _lock:
        if comfy.status().get("running"):
            return
        root = comfy_root()
        python = root and _comfy_python(root)
        if not python:
            raise StudioError("ComfyUI isn't installed. Open Setup and install it, or start your own ComfyUI.")
        log = logs() / "comfyui.log"
        if "comfy" not in _running:
            port, log = _port(8640), _fresh_log("comfyui")
            save_settings({"comfy_url": f"http://127.0.0.1:{port}"})
            gpu = hardware.report()["gpu"]
            if gpu and gpu.get("vendor") != "nvidia" and gpu.get("tier") == "light":       # built-in graphics can't help
                gpu = None
            _running["comfy"] = _spawn([python, "-s", "main.py", "--port", port, "--disable-auto-launch", *([] if gpu else ["--cpu"])],
                                       root, {"PYTHONUTF8": "1", **hardware.card_env()}, log, stdin=subprocess.DEVNULL)
    _wait("comfy", lambda: comfy.status().get("running"), log, ctx, "ComfyUI", 300)


def start_ollama(ctx=Quiet()):
    with _lock:
        if llm.ollama_models() is not None:
            return
        exe = ollama_exe()
        if not exe:
            raise StudioError("The AI director isn't installed. Open Setup and install it, or choose Gemini or Claude in Settings.")
        log = logs() / "ollama.log"
        if "ollama" not in _running:
            port, log = _port(11434), _fresh_log("ollama")
            env = {"OLLAMA_HOST": f"127.0.0.1:{port}", "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0",
                   "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1", **hardware.card_env()}
            if engines_dir() in exe.parents:
                env["OLLAMA_MODELS"] = str(engines_dir() / "Ollama-models")
            save_settings({"ollama_url": f"http://127.0.0.1:{port}"})
            _running["ollama"] = _spawn([exe, "serve"], exe.parent, env, log, stdin=subprocess.DEVNULL)
    _wait("ollama", lambda: llm.ollama_models() is not None, log, ctx, "the AI director", 90)


def ensure(engine, ctx=Quiet()):
    if engine == "vulkan" and not vulkan_installed():
        raise StudioError("The Vulkan engine isn't installed. Open Setup and install it.")
    start = {"freevideo": start_freevideo, "comfy": start_comfy, "ollama": start_ollama}.get(engine)
    if start:
        start(ctx)


# ---- installing -------------------------------------------------------------------------------------------------

def _free_gb(d):
    return shutil.disk_usage(d).free / 2**30


def components():
    """What Setup shows: every part, its size, and whether it suits this computer."""
    hw = hardware.report()
    tags = llm.ollama_models()
    model = hw["director_model"]
    has_model = bool(tags) or (tags is None and ollama_exe() is not None and settings()["director_ready"])
    vk = hw["level"] == "vulkan"
    fv_why = "" if hw["level"] == "full" else "Needs an NVIDIA RTX 30-series card or newer with 8 GB. Your card uses the lighter engine below instead." if hw["level"] in ("comfy", "vulkan") \
        else "Needs an NVIDIA RTX 30-series card or newer with 8 GB."
    if not fv_why and hw["ram_gb"] < 15:
        fv_why = f"Needs 16 GB of memory; this computer has {hw['ram_gb']:.0f} GB."
    if not fv_why and int((hw["gpu"]["driver"] or "0").split(".")[0] or 0) < 580:
        fv_why = f"Update the NVIDIA driver first: version 580 or newer is needed, this one is {hw['gpu']['driver']}."
    amd = bool(hw["gpu"]) and hw["gpu"].get("vendor") == "amd"
    can = hw["level"] in ("full", "comfy")
    here = f"{platform.machine()}".lower() in {"windows": ("amd64", "x86_64"), "mac": ("arm64",), "linux": ("x86_64", "amd64")}[PLATFORM]
    small = "" if can else "Your card uses the Vulkan engine instead." if vk else "Needs a card with 8 GB: NVIDIA GTX 10-series, Tesla P4 or newer, AMD RX 6000 or newer, or Intel Arc."
    if can and hw["ram_gb"] < 15:
        small = f"Needs 16 GB of memory; this computer has {hw['ram_gb']:.0f} GB."
    core = 0 if comfy_installed() else 8            # ComfyUI itself, when it isn't there yet
    rows = [
        {"id": "ollama", "name": "AI Director", "what": f"Writes the script, scenes and prompts on this computer (Ollama with {model})",
         "download_gb": 8.4 if vram_big(hw) else 5.2, "disk_gb": 13 if vram_big(hw) else 9, "ready": has_model, "why": ""},
        {"id": "kokoro", "name": "Kokoro voices", "what": "Narrator and character voices",
         "download_gb": 0.1, "disk_gb": 1, "ready": voice.ready(), "why": ""},
        {"id": "freevideo", "name": "Video engine", "what": "FreeVideo with MiniMax H3 for video with speech and sound, and Qwen-Image for pictures",
         "download_gb": 64, "disk_gb": 74, "ready": fv_installed(), "why": fv_why, "license": True},
        {"id": "comfy", "name": "ComfyUI", "what": "Extra picture engine with FLUX.2 Klein; also runs your own workflows",
         "download_gb": 14.6, "disk_gb": 22, "ready": comfy_installed() and klein_ready(),
         "why": "" if can else "Your card uses the Vulkan engine instead." if vk else "Its picture model needs a card with 8 GB."},
        {"id": "ltx", "name": "Fast clips", "what": "LTX-2.5 with speech and sound. The fastest choice with speech, also on 8 GB cards; 32 GB of memory helps a lot",
         "download_gb": 39.7, "disk_gb": 38 + core, "ready": comfy_installed() and pack_ready("ltx"), "why": small, "key": True,
         "pick": bool(settings()["hf_key"])},
        {"id": "fasth3", "name": "Light video engine", "what": "FastH3, a smaller MiniMax H3 for AMD, Tesla and older cards. Video with speech and sound",
         "download_gb": 38.0, "disk_gb": 36 + core, "ready": comfy_installed() and pack_ready("fasth3"), "why": small, "license": True,
         "pick": hw["level"] == "comfy"},
        {"id": "vulkan", "name": "Vulkan engine", "what": "Pictures and clips on cards the others leave out: AMD RX 5700, RX 500, Vega, BC-250, and 4 to 6 GB cards. No speech in the clips; Kokoro speaks",
         "download_gb": 13.2, "disk_gb": 14, "ready": vulkan_installed(), "pick": vk,
         "why": "" if can or vk else "Needs a graphics card with 4 GB or more."}]
    own = {"vulkan": "Vulkan", "ollama": "Ollama", "freevideo": "FreeVideo", "comfy": "ComfyUI"}
    small_files = fat32(engines_dir())
    ours_comfy = bool(comfy_root()) and engines_dir() in comfy_root().parents
    for r in rows:
        r["own"] = r["ready"] and ours_comfy if r["id"] in ("ltx", "fasth3") else r["id"] in own and (engines_dir() / own[r["id"]]).exists()       # only what this app installed can be removed here
        if r["id"] == "vulkan" and PLATFORM == "mac":
            r.update(name="Mac video engine", what="Pictures and clips on Apple's M chips. No speech in the clips; Kokoro speaks")
        if not r["ready"] and (r["id"] == "freevideo" and PLATFORM != "windows" or PLATFORM == "mac" and r["id"] in ("comfy", "ltx", "fasth3")):
            r["why"] = "Only for Windows." if r["id"] == "freevideo" else "Not for Mac. The Mac video engine makes the pictures and clips."
        elif not r["ready"] and r["id"] == "vulkan" and PLATFORM == "mac" and int(platform.mac_ver()[0].split(".")[0] or 0) < 26:
            r["why"] = "Needs macOS 26 or newer."
        elif not r["ready"] and not here and r["id"] != "kokoro":
            r["why"] = "Needs a Mac with an M chip." if PLATFORM == "mac" else "Needs a computer with an Intel or AMD processor (64-bit)."
        elif not r["ready"] and not r["why"] and small_files and r["id"] in ("freevideo", "comfy", "ltx", "fasth3"):
            r["why"] = FAT32.format(engines_dir().drive)
        r["possible"] = not r["why"]
        r.setdefault("pick", True)
        r["pick"] = r["pick"] and r["possible"]
    if amd:
        rows[0]["download_gb"] += 0.4
    d, away = engines_dir(), lost()
    return {"components": rows, "folder": str(d), "free_gb": 0 if away else round(_free_gb(d), 1), "hardware": hw, "licenses": LICENSES,
            "drives": _drives(), "lost": away}


def vram_big(hw):
    return hw["director_model"].endswith("9b")


def _usb(letter):
    """Is this a plug-in disk? Those work, but load the models slowly and can be pulled out."""
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(f"\\\\.\\{letter}:", 0, 3, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        return False
    try:
        ask, out, n = (ctypes.c_byte * 12)(), (ctypes.c_byte * 1024)(), ctypes.c_ulong()
        ok = k.DeviceIoControl(ctypes.c_void_p(h), 0x2D1400, ask, 12, out, 1024, ctypes.byref(n), None)     # ask the disk how it is connected
        return bool(ok) and int.from_bytes(bytes(out)[28:32], "little") == 7
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def choose_disk(need):
    """Before the first big download: when the usual disk is too small, take one with room. Built-in disks come before plug-in ones."""
    if lost():
        raise StudioError(f"Your models are on disk {lost()}, which isn't connected. Plug it in, or choose another disk in Setup.")
    d = engines_dir()
    if _free_gb(d) >= need + 5 or any((d / n).exists() for n in ("FreeVideo", "ComfyUI", "Ollama", "Vulkan")):
        return ""
    best = min((x for x in _drives() if x["free_gb"] >= need + 5), key=lambda x: (x["fat32"], x["usb"], -x["free_gb"]), default=None)
    if not best:
        return ""
    move_to_drive(best["drive"])
    return best["drive"]


FAT32 = "Disk {} is formatted as FAT32, which can't hold files over 4 GB, and this one needs them. Choose a disk formatted as NTFS or exFAT in Setup."


def _drives():
    if os.name != "nt":
        return []
    out = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{letter}:\\"
        if os.path.exists(root) and ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
            try:
                out.append({"drive": letter + ":", "free_gb": round(_free_gb(root)), "usb": _usb(letter), "fat32": fat32(root)})
            except OSError:
                pass
    return out


def move_to_drive(letter):
    """Put the engines on another disk. Only before anything big is installed: they can't simply be moved afterwards."""
    letter = str(letter)[:1].upper()
    if letter + ":" not in [d["drive"] for d in _drives()]:
        raise StudioError("That disk can't be found.")
    if not lost() and any((engines_dir() / n).exists() for n in ("FreeVideo", "ComfyUI", "Ollama", "Vulkan")):
        raise StudioError("Engines are already installed. To move them, uninstall them in Setup first.")
    home = data_dir().drive.upper() == letter + ":"
    save_settings({"engines_dir": "" if home else f"{letter}:\\Adatech AI Gen Engines"})
    engines_dir()


def auto_parts(license_ok):
    """Everything this computer can use. When its usual disk is too small, the engines go to the roomiest other disk."""
    v = components()
    rows = [c for c in v["components"] if c["pick"] and not c["ready"] and (license_ok or not c.get("license"))]
    if rows:
        choose_disk(sum(c["disk_gb"] for c in rows))
    return [c["id"] for c in rows]


def _unpacker(ctx):
    tool = BASE / "tools" / "7zr.exe"
    return tool if tool.is_file() else fetch(SEVENZIP[0], engines_dir() / "downloads" / "7zr.exe", ctx.progress, ctx.cancelled, "the unpacking tool", SEVENZIP[1])


def _unzip(archive, target, ctx, name):
    """Unpack into a new folder first, so a stopped unpack never looks finished."""
    tmp = target.with_name(target.name + ".unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    if archive.suffix == ".7z":
        tool = _unpacker(ctx)
        p = _spawn([tool, "x", "-y", "-bsp1", f"-o{tmp}", archive], tmp, log=_fresh_log("unpack"), stdin=subprocess.DEVNULL)
        while p.poll() is None:
            if ctx.cancelled():
                _kill(p)
                raise Cancelled()
            done = re.findall(r"(\d+)%", tail(logs() / "unpack.log", 3))
            ctx.progress(int(done[-1]) / 100 if done else None, f"Unpacking {name}")
            time.sleep(1)
        if p.returncode:
            raise StudioError(f"{name} couldn't be unpacked. {tail(logs() / 'unpack.log', 3)}")
    else:
        with zipfile.ZipFile(archive) as z:
            rows = z.infolist()
            for i, m in enumerate(rows):
                if ctx.cancelled():
                    raise Cancelled()
                z.extract(m, tmp)
                if i % 40 == 0:
                    ctx.progress(i / len(rows), f"Unpacking {name}")
    if target.exists():
        shutil.rmtree(target)
    for attempt in range(20):                   # antivirus often holds new files for a moment
        try:
            tmp.replace(target)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(1)


def _need(gb, what):
    free = _free_gb(engines_dir())
    if free < gb:
        raise StudioError(f"{what} needs about {gb:.0f} GB of free space; {engines_dir().anchor or 'the disk'} has {free:.0f} GB. "
                          "Free some space or choose another disk in Setup.")


def _untar(f, to, ctx, name):
    """A .tgz, or the .tar.zst that Linux programs come in."""
    ctx.progress(None, f"Unpacking {name}")
    to.mkdir(parents=True, exist_ok=True)
    if f.name.endswith(".zst"):
        import zstandard
        with f.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as s, tarfile.open(fileobj=s, mode="r|") as t:
            t.extractall(to, filter="tar")
    else:
        with tarfile.open(f) as t:
            t.extractall(to, filter="tar")


def _comfy_linux(ctx):
    """ComfyUI and a Python of its own, as the Windows package has. uv fetches both, so nothing on the computer itself changes."""
    d = engines_dir()
    root, uv = d / "ComfyUI" / "ComfyUI-0.49.0", d / "uv" / "uv"
    if not uv.is_file():
        z = fetch(UV[0], d / "downloads" / "uv.tar.gz", lambda f, t: ctx.progress(f * 0.01, t), ctx.cancelled, "uv", UV[1])
        _untar(z, d / "uv", ctx, "uv")
        next((d / "uv").glob("*/uv")).replace(uv)
        z.unlink()
    if not (root / "main.py").is_file():
        z = fetch(COMFY_ZIP[0], d / "downloads" / "comfyui.zip", lambda f, t: ctx.progress(0.01 + f * 0.01, t), ctx.cancelled, "ComfyUI", COMFY_ZIP[1])
        _unzip(z, d / "ComfyUI", ctx, "ComfyUI")
        z.unlink()
    gpu, env, log = hardware.report()["gpu"], {"UV_CACHE_DIR": str(d / "uv" / "cache"), "UV_PYTHON_INSTALL_DIR": str(d / "uv" / "python")}, _fresh_log("comfyui-setup")
    kind = TORCH[comfy_build(gpu)] if gpu and gpu["vendor"] == "nvidia" else "cpu"
    python = root / ".venv" / "bin" / "python"
    for i, (args, text) in enumerate(((["venv", "--python", "3.12", "--clear", root / ".venv"], "Setting up Python"),
                                      (["pip", "install", "--python", python, "--index-url", f"https://download.pytorch.org/whl/{kind}", "torch==2.14.1", "torchvision", "torchaudio"], "Downloading PyTorch, about 3 GB"),
                                      (["pip", "install", "--python", python, "-r", root / "requirements.txt"], "Finishing ComfyUI"))):
        p = _spawn([uv, *args], root, env, log, stdin=subprocess.DEVNULL)
        try:
            while p.poll() is None:
                if ctx.cancelled():
                    raise Cancelled()
                ctx.progress(0.02 + 0.04 * i, text)
                time.sleep(1)
        finally:
            _kill(p)
        if p.returncode:
            shutil.rmtree(root / ".venv", ignore_errors=True)          # or it would look installed
            raise StudioError("ComfyUI couldn't be set up. " + tail(log, 3)[-500:])
    shutil.rmtree(d / "uv" / "cache", ignore_errors=True)


def install_ollama(ctx, tag="", check=None):
    """The program, then one writing model: the given one, or what suits this computer when there is none yet."""
    d = engines_dir()
    if llm.ollama_models() is None and not ollama_exe():
        _need(6, "The AI director")
        url, sha = OLLAMA_UNIX.get(PLATFORM, OLLAMA)
        z = fetch(url, d / "downloads" / url.rsplit("/", 1)[1], lambda f, t: ctx.progress(f * 0.4, t), ctx.cancelled, "Ollama", sha)
        (_unzip if PLATFORM == "windows" else _untar)(z, d / "Ollama", ctx, "Ollama")
        z.unlink()
        gpu = hardware.report()["gpu"]
        if PLATFORM == "windows" and gpu and gpu.get("vendor") == "amd" and gpu.get("tier") == "comfy":
            z = fetch(OLLAMA_AMD[0], d / "downloads" / "ollama-amd.zip", lambda f, t: ctx.progress(f * 0.4, t), ctx.cancelled, "Ollama for AMD", OLLAMA_AMD[1])
            with zipfile.ZipFile(z) as extra:
                extra.extractall(d / "Ollama")
            z.unlink()
    start_ollama(ctx)
    have = llm.ollama_models()
    if tag and tag not in (have or []) or not have:
        if check:
            check()
        if fat32(ollama_models_dir()) and (tag or hardware.report()["director_model"]) not in ("qwen3.5:2b", "qwen3.5:4b"):
            raise StudioError(FAT32.format(ollama_models_dir().drive) + " Or choose a smaller writer in Models.")
        llm.pull(tag or hardware.report()["director_model"], ctx)
    save_settings({"director_ready": True})


def install_vulkan(ctx):
    """One small program and its models. It needs only the graphics driver, no CUDA or ROCm."""
    d = engines_dir() / "Vulkan"
    if not vulkan.exe().is_file():
        _need(14, "The Vulkan engine")
        url, sha = SDCPP[PLATFORM]
        z = fetch(url, d / "engine.zip", lambda f, t: ctx.progress(f * 0.01, t), ctx.cancelled, "the Vulkan engine", sha)
        _unzip(z, d / "engine", ctx, "the Vulkan engine")
        z.unlink()
        found = next((f for f in (d / "engine").rglob(vulkan.exe().name)), None)
        if found and found.parent != d / "engine":          # some builds keep the program in a folder of its own
            for f in list(found.parent.iterdir()):
                f.replace(d / "engine" / f.name)
        if os.name != "nt":
            vulkan.exe().chmod(0o755)
    sizes = [2.46, 2.5, 0.34, 4.21, 3.66, 0.02]
    for i, (name, url, sha) in enumerate(models.VULKAN):
        fetch(url, vulkan.model(name), lambda f, t, i=i: ctx.progress(0.01 + 0.99 * (sum(sizes[:i]) + f * sizes[i]) / sum(sizes), t), ctx.cancelled, sha256=sha)


def install_comfy(ctx, pack="klein"):
    """ComfyUI built for this card, and then one set of models."""
    d = engines_dir()
    if not comfy_installed():
        _need(8, "ComfyUI")
        gpu = hardware.report()["gpu"]
        if PLATFORM == "linux":
            _comfy_linux(ctx)
        else:
            name, sha = COMFY_FILES[comfy_build(gpu)]
            z = fetch(COMFY + name, d / "downloads" / name, lambda f, t: ctx.progress(f * 0.15, t), ctx.cancelled, "ComfyUI", sha)
            _unzip(z, d / "ComfyUI", ctx, "ComfyUI")
            z.unlink()
    save_settings({"comfy_dir": str(comfy_root())})
    if hardware.report()["level"] in ("full", "comfy") and not pack_ready(pack):
        if pack == "ltx" and not settings()["hf_key"]:
            raise StudioError("Save your Hugging Face key in Setup first. LTX-2.5 can't be downloaded without one.")
        if pack == "fasth3" and not settings()["h3_license_ok"]:
            raise StudioError("Read and accept the model licence in Setup first.")
        _need(14 if pack == "klein" else 38, "This model")
        models.get_pack(pack, lambda f, t: ctx.progress(0.15 + f * 0.85, t), ctx.cancelled)


def install_freevideo(ctx):
    """FreeVideo's own unattended setup, with its progress shown in our window. Running it again carries on."""
    if os.name != "nt":
        raise StudioError("Get FreeVideo for this computer from github.com/FlashML-org/FreeVideo")
    if not settings()["h3_license_ok"]:
        raise StudioError("Read and accept the model licence in Setup first.")
    d, src = engines_dir(), fv_source()
    if not (src / "setup.ps1").is_file():
        z = fetch(FV_ZIP, d / "downloads" / "freevideo.zip", lambda f, t: ctx.progress(f * 0.02, t), ctx.cancelled, "FreeVideo")
        _unzip(z, d / "FreeVideo-unpacked", ctx, "FreeVideo")
        inner = next(p for p in (d / "FreeVideo-unpacked").iterdir() if (p / "setup.ps1").is_file())
        inner.replace(src)
        shutil.rmtree(d / "FreeVideo-unpacked", ignore_errors=True)
        z.unlink()
    if not fv_installed():
        _need(70, "The video engine")
    stop("freevideo")
    root, log = d / "FreeVideo", _fresh_log("freevideo-setup")
    cmd = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", src / "setup.ps1", "--root", root,
           "--yes", "--accept-model-license", "--no-launch", "--plain", "--image-model", "--image-choice", "qwen"]
    env = {"FREEVIDEO_HOME": str(root), "FREEVIDEO_UI_EVENTS": "1", "NO_COLOR": "1", "PYTHONUTF8": "1", **hardware.card_env()}
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if curl.is_file():              # its setup stops when the computer has two curl.exe, as with Git for Windows
        env["FREEVIDEO_CURL"] = str(curl)
    p = _spawn(cmd, src, env,
               stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    lines, phase = [], [0, 1]

    def read():
        with log.open("wb") as f:
            for raw in p.stdout:
                f.write(raw)
                f.flush()
                text = raw.decode("utf-8", "replace").strip()
                if text.startswith("{"):
                    try:
                        _show(json.loads(text), phase, ctx)
                        continue
                    except ValueError:
                        pass
                if text.startswith("Image model: ") and text.endswith("%"):
                    ctx.progress(0.75 + 0.0025 * int(text[13:-1]), "Downloading the picture model: " + text[13:])
                    continue
                if text:
                    lines.append(text)
                    del lines[:-60]
    t = threading.Thread(target=read, daemon=True)
    t.start()
    while p.poll() is None:
        if ctx.cancelled():
            _kill(p)
            raise Cancelled()
        time.sleep(0.5)
    t.join(5)
    pictures = not any("image model was not downloaded" in ln for ln in lines)
    save_settings({"fv_images_ok": pictures})
    if _ready(root) and not p.returncode and not pictures:
        raise StudioError("The video part is ready, but the picture model wasn't downloaded. Try again to continue. " + _why(lines))
    if p.returncode or not _ready(root):
        raise StudioError("The video engine couldn't be installed. " + _why(lines) + f" Try again to continue where it stopped. Full log: {log}")


def _show(v, phase, ctx):
    if v.get("event") != "freevideo_ui":
        if v.get("label") or v.get("message"):
            ctx.progress(None, str(v.get("label") or v.get("message"))[:140])
        return
    if v["kind"] == "phase":
        phase[:] = [v.get("done") or 0, v.get("total") or 1]
        ctx.progress(0.02 + 0.73 * phase[0] / phase[1], v.get("label", ""))
    elif v["kind"] in ("task", "progress"):
        done, total, left = v.get("done") or 0, v.get("total") or 0, v.get("remaining_seconds")
        part = min(1, done / total) if total else 0
        text = v.get("label", "")
        if v.get("unit") == "bytes" or total > 2**22:
            text += f": {done / 2**30:.1f} of {total / 2**30:.1f} GB"
        elif v.get("detail"):
            text += ": " + str(v["detail"])
        if left:
            text += f", about {max(1, round(left / 60))} min left"
        ctx.progress(0.02 + 0.73 * (phase[0] + part) / phase[1], text[:180])


def _why(lines):
    blocked = [ln[9:] for ln in lines if ln.startswith("BLOCKED: ")]
    if blocked:
        return " ".join(blocked)[:600]
    marks = ("failed", "error", "insufficient", "requires", "[cuda", "missing", "could not", "unsupported", "need ")
    hits = [ln.strip("│✕ ") for ln in lines if any(m in ln.lower() for m in marks) and "All files retained" not in ln]
    return " ".join(dict.fromkeys(hits[-3:] or lines[-3:]))[:600]


def uninstall(what):
    """Removes only what this app installed, inside its own engines folder."""
    if what in ("ltx", "fasth3"):
        stop("comfy")
        for rel, _, _ in models.PACKS[what][2]:
            (models.models_dir() / rel).unlink(missing_ok=True)
        return
    names = {"vulkan": ["Vulkan"], "freevideo": ["FreeVideo", fv_source().name], "comfy": ["ComfyUI"], "ollama": ["Ollama", "Ollama-models"]}.get(what)
    if not names:
        raise StudioError("That can't be removed here.")
    stop(what)
    for n in names:
        shutil.rmtree(engines_dir() / n, ignore_errors=True)
    if any((engines_dir() / n).exists() for n in names):
        raise StudioError("Some files are still in use. Restart the computer and try again.")
    if what == "ollama":
        save_settings({"director_ready": False})
    if what == "comfy":
        save_settings({"comfy_dir": ""})
