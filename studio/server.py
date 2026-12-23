"""The local web server behind the window. Only this computer can reach it."""
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, config, director, film, finder, hardware, llm, media, services, store, voice
from .config import WEB, StudioError, http, public_settings, save_settings
from .engines import comfy, freevideo
from .jobs import Queue

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/webp", ".webp")
MAX_UPLOAD = 300 * 2**20
Q = None
WINDOW = None
_status = {"at": 0, "value": None}
_status_lock = threading.Lock()


def engine_status(fresh=False):
    with _status_lock:
        if fresh or time.time() - _status["at"] > 8:
            tags = llm.ollama_models()
            _status.update(value={
                "freevideo": {**freevideo.status(), "installed": services.fv_installed(), "ours": services.ours("freevideo")},
                "comfy": {**comfy.status(), "installed": services.comfy_installed(), "ours": services.ours("comfy")},
                "ollama": {"running": tags is not None, "models": tags or [], "installed": bool(services.ollama_exe()), "ours": services.ours("ollama")},
                "clips": services.clips_ready(), "kokoro": voice.ready(), "hardware": hardware.report()}, at=time.time())
        return _status["value"]


# ---- actions: every one takes the JSON body and returns JSON ----------------------------------------------------

def a_state(b):
    return {"version": __version__, "projects": store.listing(), "jobs": Q.view()}


def a_choices(b):
    return {"styles": {k: v[0] for k, v in director.STYLES.items()}, "voices": {k: v[0] for k, v in voice.VOICES.items()},
            "framings": director.FRAMINGS, "cameras": director.CAMERAS, "options": store.OPTIONS}


def a_project(b):
    p = store.load(b["id"])
    return {"project": store.public(p), "jobs": [j for j in Q.view() if j["pid"] == p["id"]], "estimate": Q.estimate(p),
            "parts": len(film.parts_of(p)) if p["scenes"] else 0}


def a_create(b):
    p = store.create(b.get("title"), b.get("story"), b.get("options"))
    if b.get("autopilot"):
        Q.autopilot(p["id"])
    return {"id": p["id"]}


def a_delete(b):
    Q.cancel(pid=b["id"])
    for _ in range(40):
        if not Q.active(b["id"]):
            break
        time.sleep(0.25)
    store.delete(b["id"])


def a_options(b):
    with store.edit(b["id"]) as p:
        before = p["options"].get("budget", 0)
        p["options"] = store.clean_options(b.get("options"), {**store.OPTIONS, **p["options"]})
        if p["options"]["budget"] != before:            # a new time limit is worked out afresh
            for _, s in store.shots(p):
                if s.pop("cut_for_time", False):
                    s["animate"] = True
        for k in ("title", "story", "logline"):
            if isinstance(b.get(k), str):
                p[k] = b[k].strip()
        if isinstance(b.get("title"), str):
            p["user_title"] = bool(p["title"])


TEXT = {"character": ("name", "role", "look", "clothes", "tag", "voice", "voice_id", "gender"), "location": ("name", "description"),
        "scene": ("title", "summary", "mood", "time", "location"),
        "shot": ("framing", "camera", "picture", "action", "narration", "sound", "image_prompt", "video_prompt")}


def a_edit(b):
    """Change one thing in the script by hand."""
    kind, v = b["kind"], b["values"]
    with store.edit(b["id"]) as p:
        if kind == "shot":
            _, row = store.find_shot(p, b["target"])
        else:
            row = store.find(p[{"character": "characters", "location": "locations", "scene": "scenes"}[kind]], b["target"], kind)
        for k in TEXT[kind]:
            if isinstance(v.get(k), str):
                row[k] = v[k].strip()[:6000]
        if kind == "scene":
            store.find(p["locations"], row["location"], "location")
        if kind == "shot":
            ids = {c["id"] for c in p["characters"]}
            if isinstance(v.get("animate"), bool):
                row["animate"] = v["animate"]
                row.pop("cut_for_time", None)
            if isinstance(v.get("characters"), list):
                row["characters"] = [c for c in v["characters"] if c in ids]
            if isinstance(v.get("lines"), list):
                row["lines"] = [{"speaker": x["speaker"], "text": str(x["text"]).strip()[:600], "emotion": str(x.get("emotion", ""))[:60]}
                                for x in v["lines"] if x.get("speaker") in ids and str(x.get("text", "")).strip()]
                row["seconds"] = director.shot_seconds(row["lines"], row["narration"])
            if isinstance(v.get("seconds"), (int, float)):
                row["seconds"] = min(10.0, max(2.0, float(v["seconds"])))


def a_shot_op(b):
    """add (after), delete, up, down"""
    with store.edit(b["id"]) as p:
        if b["op"] == "add" and b.get("scene"):
            store.find(p["scenes"], b["scene"], "scene")["shots"].append(director.new_shot())
            return
        scene, s = store.find_shot(p, b["target"])
        rows = scene["shots"]
        i = rows.index(s)
        if b["op"] == "delete":
            rows.pop(i)
        elif b["op"] == "add":
            rows.insert(i + 1, director.new_shot({"characters": list(s["characters"])}))
        elif b["op"] in ("up", "down"):
            k = i + (1 if b["op"] == "down" else -1)
            if 0 <= k < len(rows):
                rows[i], rows[k] = rows[k], rows[i]


def a_make(b):
    pid = b["id"]
    with store.edit(pid) as p:
        p["notice"] = ""
    n = Q.make(pid, b["what"], b.get("targets"), str(b.get("note", ""))[:2000])
    return {"queued": n}


def a_autopilot(b):
    Q.autopilot(b["id"], bool(b.get("on", True)))


def a_approve(b):
    with store.edit(b["id"]) as p:
        p["script_ok" if b["what"] == "script" else "images_ok"] = True
        p["autopilot"] = True
    Q.advance(b["id"])


def a_cancel(b):
    Q.cancel(b.get("job"))


def a_prompts(b):
    p = store.load(b["id"])
    rows = director.picture_prompts(p)
    for scene, s in store.shots(p):
        next(r for r in rows if r["id"] == s["id"])["video"] = director.video_prompt(p, scene, s)
    return {"prompts": rows}


def a_handoff(b):
    return {"text": director.handoff(store.load(b["id"]))}


def a_import_script(b):
    with store.edit(b["id"]) as p:
        director.apply_full(p, str(b.get("text", "")))
        n = sum(1 for _ in store.shots(p))
    Q.advance(b["id"])
    return {"scenes": len(p["scenes"]), "shots": n}


def a_screenplay(b):
    return {"text": director.screenplay(store.load(b["id"]))}


def a_image_link(b):
    """Bring in a picture from its web address."""
    url = str(b.get("url", "")).strip()
    m = re.match(r"data:image/[\w+.-]+;base64,(.+)", url, re.S)
    if m:
        import base64
        data = base64.b64decode(m[1])
    else:
        if not re.match(r"https?://", url):
            raise StudioError("Paste a link that starts with https://")
        data = http(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60, raw=True)
        if data.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
            raise StudioError("That link opens a web page, not the picture itself. In Gemini, right-click the picture, choose Copy image, "
                              "click the shot here and press Ctrl+V. You can also download it and drop it here.")
    rel = Q.set_picture(b["id"], b["target"], data)
    Q.advance(b["id"])
    return {"image": rel}


def a_voice_try(b):
    p = store.load(b["id"])
    f = store.ensure_dirs(p["id"]) / "audio" / f"try-{b['voice'] if b['voice'] in voice.VOICES else 'x'}.wav"
    voice.say(str(b.get("text") or "My name is on that paper, and today, everybody will know the truth.")[:300], f, b["voice"])
    return {"file": f"audio/{f.name}"}


def a_voice_clear(b):
    with store.edit(b["id"]) as p:
        store.find(p["characters"], b["target"], "character")["voice_file"] = ""


def a_music_clear(b):
    with store.edit(b["id"]) as p:
        p["options"]["music"] = ""


def a_settings(b):
    if b.get("values"):
        save_settings(b["values"])
        freevideo._token.clear()
    return {"settings": public_settings()}


def a_engines(b):
    return {**engine_status(bool(b.get("fresh"))), "errors": _engine_errors}


def a_setup(b):
    """What can be installed here, and what already is."""
    if b.get("drive"):
        services.move_to_drive(b["drive"])
    return {"setup": services.components(), "license_ok": public_settings()["h3_license_ok"]}


def a_install(b):
    """One click: queue every chosen part. They install one after another and carry on after a restart."""
    rows = {c["id"]: c for c in services.components()["components"]}
    want = [k for k in ("kokoro", "ollama", "freevideo", "comfy", "ltx", "fasth3") if k in (b.get("parts") or [])]
    if not want:
        raise StudioError("Choose at least one part to install.")
    for k in want:
        if not rows[k]["possible"]:
            raise StudioError(f"{rows[k]['name']}: {rows[k]['why']}")
    if "ltx" in want and not public_settings()["hf_key_set"]:
        raise StudioError("Fast clips need a free Hugging Face key. Add it in Setup first.")
    if ("freevideo" in want or "fasth3" in want) and not public_settings()["h3_license_ok"]:
        if b.get("license") is not True:
            raise StudioError("Read the model licence and tick the box to accept it first.")
        save_settings({"h3_license_ok": True})
    for k in want:
        if not rows[k]["ready"]:
            Q.add(k)


def a_install_all(b):
    """What the Windows installer asks for: every part that suits this computer."""
    ok = b.get("license") is True or public_settings()["h3_license_ok"]
    parts = services.auto_parts(ok)
    if parts:
        a_install({"parts": parts, "license": ok})
    return {"parts": parts}


def a_find(b):
    """Look for a story. Only the words typed here are sent, and only to the chosen site."""
    return {"rows": finder.search(b.get("site"), b.get("words"))}


def a_read_story(b):
    return {"story": finder.read(b.get("site"), b["page"])}


def a_ideas(b):
    """Without words: the ideas made last time. With words: ask the director for new ones."""
    words = str(b.get("words") or "").strip()[:200]
    if words:
        Q.add("ideas", target=words, title="Thinking of stories")
    try:
        saved = json.loads((config.data_dir() / "ideas.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {"words": "", "ideas": []}
    return {**saved, "job": next((j for j in reversed(Q.view()) if j["kind"] == "ideas"), None)}


def a_focus(b):
    """The app was opened a second time: bring its window to the front."""
    if WINDOW:
        WINDOW.restore()
        WINDOW.show()
    return {"window": bool(WINDOW)}


def a_uninstall(b):
    if Q.installing("ollama", "freevideo", "comfy", "ltx", "fasth3"):
        raise StudioError("Wait for the installation to finish or stop it first.")
    services.uninstall(b["part"])


def a_engine(b):
    """Start or stop an engine by hand; jobs do this by themselves."""
    if b["name"] not in ("freevideo", "comfy", "ollama"):
        raise StudioError("Unknown engine.")
    if b.get("on"):
        threading.Thread(target=_start_engine, args=(b["name"],), daemon=True).start()
    else:
        services.stop(b["name"])
    _status["at"] = 0


def _start_engine(name):
    try:
        services.ensure(name)
    except StudioError as e:
        _engine_errors[name] = str(e)
    else:
        _engine_errors.pop(name, None)
    _status["at"] = 0


_engine_errors = {}


def a_open(b):
    """Show the project's folder in Explorer / Finder."""
    f = store.folder(b["id"])
    if b.get("file"):
        f = store.media(b["id"], b["file"])
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(f)] if f.is_file() else ["explorer", str(f)])
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(f if f.is_dir() else f.parent)])


def upload(q, data):
    pid, kind, target, name = q.get("id", ""), q.get("kind", ""), q.get("target", ""), q.get("name", "")
    if kind == "picture":
        rel = Q.set_picture(pid, target, data)
        Q.advance(pid)
        return {"image": rel}
    if kind in ("music", "voice"):
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"):
            raise StudioError("Choose an audio file: MP3, WAV, M4A, OGG or FLAC.")
        root = store.ensure_dirs(pid)
        if kind == "voice":
            store.find(store.load(pid)["characters"], target, "character")
        raw = root / "audio" / f"{kind}-{store.new_id()}{ext}"
        raw.write_bytes(data)
        info = media.probe(raw)
        if not info["audio"]:
            raw.unlink()
            raise StudioError("There's no sound in that file.")
        with store.edit(pid) as p:
            if kind == "music":
                p["options"]["music"] = f"audio/{raw.name}"
            else:
                if info["seconds"] < 2:
                    raise StudioError("A voice sample needs at least 2 seconds of speech.")
                wav = raw.with_name(f"voice-{target}-{store.new_id()}.wav")
                media.voice_sample(raw, wav)
                store.find(p["characters"], target, "character")["voice_file"] = f"audio/{wav.name}"
        return {}
    raise StudioError("Unknown upload.")


ACTIONS = {k[2:]: v for k, v in list(globals().items()) if k.startswith("a_") and callable(v)}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AdatechAIGen"

    def log_message(self, *a):
        pass

    def _local(self):
        """Refuse other computers and web pages that try to reach this server through a made-up name."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost") and self.client_address[0] == "127.0.0.1"

    def _send(self, status, body, kind="application/json", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, value, status=200):
        self._send(status, json.dumps(value, ensure_ascii=False).encode())

    def do_POST(self):
        # The page's own header: other web sites can't send it, so they can't start work or read projects.
        size = int(self.headers.get("Content-Length") or 0)
        if not self._local() or self.headers.get("X-Studio") != "1" or size > MAX_UPLOAD:
            self.close_connection = True
            return self._json({"error": "Refused."}, 403)
        body = self.rfile.read(size)
        url = urllib.parse.urlsplit(self.path)
        try:
            if url.path == "/api/upload":
                q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                return self._json({"ok": True, **upload(q, body)})
            fn = ACTIONS.get(url.path.removeprefix("/api/"))
            if not fn:
                return self._json({"error": "Unknown action."}, 404)
            b = json.loads(body or b"{}")
            if not isinstance(b, dict):
                raise StudioError("Bad request.")
            return self._json({"ok": True, **(fn(b) or {})})
        except StudioError as e:
            return self._json({"error": str(e)}, 400)
        except (KeyError, ValueError, TypeError) as e:
            return self._json({"error": f"Bad request: {e}"}, 400)
        except Exception as e:      # noqa: BLE001 - the page must hear about it
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_GET(self):
        if not self._local():
            return self._json({"error": "Refused."}, 403)
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        try:
            m = re.fullmatch(r"/media/([a-z0-9-]+)/(.+)", path)
            if m:
                return self._file(store.media(m[1], m[2]))
            f = (WEB / (path.lstrip("/") or "index.html")).resolve()
            if WEB.resolve() not in f.parents or not f.is_file():
                return self._json({"error": "Not found."}, 404)
            return self._file(f)
        except StudioError as e:
            return self._json({"error": str(e)}, 404)
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    do_HEAD = do_GET

    def _file(self, f):
        size, start, end = f.stat().st_size, 0, None
        kind = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        status, extra = 200, {"Accept-Ranges": "bytes"}
        end = size - 1
        if m and (m[1] or m[2]) and size:
            start = int(m[1]) if m[1] else max(0, size - int(m[2]))
            end = min(end, int(m[2])) if m[1] and m[2] else end
            if start > end:
                return self._send(416, b"", kind, {"Content-Range": f"bytes */{size}"})
            status, extra["Content-Range"] = 206, f"bytes {start}-{end}/{size}"
        self.send_response(status)
        self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":
            return
        with f.open("rb") as s:
            s.seek(start)
            left = end - start + 1
            while left > 0 and (chunk := s.read(min(1 << 18, left))):
                self.wfile.write(chunk)
                left -= len(chunk)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"       # on Windows this would let two copies share a port


def start(port=8790):
    global Q
    for p in [port, *range(port + 1, port + 20), 0]:
        try:
            srv = Server(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    Q = Queue()
    Q.start()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def stop(srv):
    Q.close()
    services.stop_all()
    srv.shutdown()
    srv.server_close()
