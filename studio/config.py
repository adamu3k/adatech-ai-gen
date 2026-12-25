"""Folders, settings and small helpers everything else uses."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

APP = "Adatech AI Gen"
FROZEN = bool(getattr(sys, "frozen", False))
BASE = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent.parent
WEB = BASE / "web"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PLATFORM = "windows" if os.name == "nt" else "mac" if sys.platform == "darwin" else "linux"


def data_dir():
    if os.environ.get("ADATECH_DATA"):
        d = Path(os.environ["ADATECH_DATA"])
    elif os.name == "nt":
        d = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Adatech AI Gen"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / "Adatech AI Gen"
    else:
        d = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "adatech-ai-gen"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULTS = {
    "projects_dir": "",
    # the AI director
    "director": "ollama",                   # ollama | gemini | claude
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "",                     # empty = the best one installed
    "gemini_key": "",
    "gemini_text_model": "gemini-3.8-flash",
    "gemini_image_model": "gemini-nano-banana-3",
    "claude_key": "",
    "hf_key": "",                           # Hugging Face, only to download LTX-2.5
    "claude_model": "claude-sonnet-5-6",
    # pictures and video
    "image_engine": "auto",                 # auto | freevideo | comfy | vulkan | gemini | manual
    "video_engine": "auto",                 # auto | freevideo | ltx | fasth3 | vulkan | comfy | motion
    "freevideo_url": "http://127.0.0.1:8188",
    "gpu": "",                              # empty = the most able card
    "card_as": "",                          # empty = worked out; full | comfy | vulkan | light when the user knows better
    "share": False,                         # phones and other computers may use this app, with the key below
    "share_key": "",
    "share_port": 8791,
    "check_updates": True,                  # ask GitHub once a day whether there is a new version
    "paused": False,                        # the queue waits until the user lets it go on
    "cool_down": True,
    "max_temp": 82,
    "engines_dir": "",                      # empty = inside the app's own data folder
    "h3_license_ok": False,
    "director_ready": False,
    "fv_images_ok": True,
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_dir": "",
    "vulkan_image_model": "auto",           # auto | klein | klein8 | zimage
    "comfy_image_model": "klein",           # klein | zimage | custom
    "comfy_video_model": "h3",              # h3 | custom
    "comfy_image_workflow": "",
    "comfy_video_workflow": "",
    "free_vram_between_stages": True,
    "still_fallback": True,
}
SECRETS = ("gemini_key", "claude_key", "hf_key", "share_key")
_lock = threading.RLock()
_settings = None


def write_json(path, value):
    """Save in one step, so a crash or power cut never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:             # Windows: antivirus or a reader has it open
            if attempt == 5:
                raise
            threading.Event().wait(0.05 * (attempt + 1))


def settings():
    global _settings
    with _lock:
        if _settings is None:
            saved = {}
            try:
                saved = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            _settings = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
        return dict(_settings)


def save_settings(changes):
    global _settings
    with _lock:
        now = settings()
        for key, value in changes.items():
            if key not in DEFAULTS or (key in SECRETS and value is None):
                continue
            if not isinstance(value, type(DEFAULTS[key])):
                raise ValueError(f"{key}: wrong kind of value")
            now[key] = value.strip() if isinstance(value, str) else value
        write_json(data_dir() / "settings.json", now)
        _settings = now
        return dict(now)


def public_settings():
    """What the page may see: keys are shown only as set / not set."""
    s = settings()
    for key in SECRETS:
        s[key + "_set"] = bool(s.pop(key))
    s["projects_dir"] = str(projects_dir())
    return s


def projects_dir():
    p = settings()["projects_dir"]
    d = Path(p) if p else (data_dir() / "projects" if os.environ.get("ADATECH_DATA")
                           else Path.home() / ("Movies" if PLATFORM == "mac" else "Videos") / "Adatech AI Gen")
    d.mkdir(parents=True, exist_ok=True)
    return d


class StudioError(Exception):
    """A problem the user can read and act on."""


class Cancelled(Exception):
    pass


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # this computer: never by proxy


def _is_local(url):
    return re.match(r"https?://(127\.|localhost|\[::1\])", url) is not None


_silent = {}            # address -> when it last failed to answer


def _knock(url):
    """Windows needs two seconds to say that nothing listens on a port of this computer. A program that is there answers at once."""
    at = urllib.parse.urlsplit(url)
    if time.time() - _silent.get(at.netloc, 0) < 3:
        raise Unreachable("Nothing answers there.")
    try:
        socket.create_connection((at.hostname, at.port or 80), timeout=0.4).close()
        _silent.pop(at.netloc, None)
    except OSError:
        _silent[at.netloc] = time.time()
        raise Unreachable("Nothing answers there.") from None


def http(url, body=None, headers=None, method=None, timeout=60, raw=False):
    """One request; JSON in and out unless raw. Raises HttpError or Unreachable."""
    headers = dict(headers or {})
    data = body
    if body is not None and not isinstance(body, (bytes, bytearray)):
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    headers.setdefault("User-Agent", "adatech-ai-gen")
    if _is_local(url) and os.name == "nt":
        _knock(url)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with (_opener.open if _is_local(url) else urllib.request.urlopen)(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from None
    except (urllib.error.URLError, OSError) as e:
        raise Unreachable(str(getattr(e, "reason", e))) from None
    if raw:
        return payload
    try:
        return json.loads(payload or b"{}")
    except ValueError:
        raise HttpError(200, "not JSON: " + payload[:200].decode("utf-8", "replace")) from None


class HttpError(StudioError):
    def __init__(self, status, text):
        self.status, self.text = status, text
        try:
            v = json.loads(text)
            self.data = v if isinstance(v, dict) else {}
        except ValueError:
            self.data = {}
        err = self.data.get("error")
        msg = (err.get("message") or err.get("code")) if isinstance(err, dict) else err
        nxt = err.get("next") if isinstance(err, dict) else None
        super().__init__(f"{msg or text[:400] or 'no details'}" + (f" {nxt}" if nxt else "") + f" (HTTP {status})")


class Unreachable(StudioError):
    pass


def run(cmd, **kw):
    kw.setdefault("capture_output", True)
    return subprocess.run([str(c) for c in cmd], creationflags=NO_WINDOW, **kw)


def fat32(path):
    """Is this folder on a FAT32 disk? Those can't hold a file of 4 GB or more, however much room is left."""
    if os.name != "nt":
        return False
    import ctypes
    name = ctypes.create_unicode_buffer(32)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(Path(path).absolute().anchor, None, 0, None, None, None, name, 32)
    return bool(ok) and name.value.upper() in ("FAT32", "FAT")


def slug(text, fallback="movie"):
    s = re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-").lower()[:50].strip("-")
    return s or fallback
