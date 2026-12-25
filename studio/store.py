"""Projects: one folder each, with project.json and every picture, clip and film."""
import copy
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from .config import WEB, StudioError, projects_dir, slug, write_json

ID = re.compile(r"[a-z0-9-]{3,80}")
_locks, _guard = {}, threading.Lock()

FORMATS = {     # (width, height), all multiples of 32 as H3 needs
    "16:9": {"draft": (640, 384), "balanced": (960, 544), "quality": (1344, 768)},
    "9:16": {"draft": (384, 640), "balanced": (544, 960), "quality": (768, 1344)},
    "1:1": {"draft": (512, 512), "balanced": (704, 704), "quality": (1024, 1024)},
}
EXPORT = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}

OPTIONS = {
    "aspect": "16:9", "quality": "balanced", "minutes": 2.0, "style": "nollywood", "style_text": "",
    "language": "English", "accent": "Nigerian English", "sound": "model", "same_voices": False,
    "narration": False, "narrator_voice": "bm_george", "subtitles": True, "music": "", "music_volume": 14,
    "title_card": True, "export": "1080p", "approve_script": True, "approve_images": True,
    "budget": 0,            # minutes the clips may take; 0 = as long as it takes
    "pictures": "all",      # few = a shot with the same people carries on from the last frame of the one before
    "drawn_by": "auto",     # hand = the user brings the pictures, whatever Settings says; none = a presentation with words only
    "kind": "movie",        # slides = a presentation
    "theme": "night", "presenter": "", "moving": False,      # presentations: colours, whose name is on the cover, AI clips instead of gliding pictures
}
CHOICES = {"aspect": tuple(FORMATS), "quality": ("draft", "balanced", "quality"),
           "pictures": ("all", "few"), "drawn_by": ("auto", "hand", "none"), "kind": ("movie", "slides"), "theme": ("night", "light", "forest", "sunset", "gold"), "sound": ("model", "kokoro", "silent"), "export": ("720p", "1080p")}


def export_size(o):
    w, h = EXPORT[o["aspect"]]
    return (w, h) if o["export"] == "1080p" else (w * 2 // 3, h * 2 // 3)


def new_id():
    return uuid.uuid4().hex[:8]


def lock(pid):
    with _guard:
        return _locks.setdefault(pid, threading.RLock())


def folder(pid):
    if not ID.fullmatch(pid or ""):
        raise StudioError("Unknown project.")
    return projects_dir() / pid


def clean_options(values, base=None):
    out = dict(base or OPTIONS)
    for k, v in (values or {}).items():
        if k not in OPTIONS:
            continue
        kind = type(OPTIONS[k])
        if kind is float and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = float(v)
        if not isinstance(v, kind) or (k in CHOICES and v not in CHOICES[k]):
            raise StudioError(f"That value for {k} isn't valid.")
        out[k] = v
    out["minutes"] = min(60.0, max(0.25, out["minutes"]))
    out["budget"] = min(10000, max(0, out["budget"]))
    out["music_volume"] = min(100, max(0, out["music_volume"]))
    return out


def create(title, story, options=None):
    story = (story or "").strip()
    if not story:
        raise StudioError("Write your story first. One paragraph is enough.")
    title = (title or "").strip()
    pid = f"{slug(title or story[:40])}-{new_id()[:5]}"
    p = {"id": pid, "title": title, "user_title": bool(title), "story": story, "created": time.time(),
         "options": clean_options(options), "logline": "", "characters": [], "locations": [], "scenes": [],
         "stage": "new", "autopilot": False, "script_ok": False, "images_ok": False, "films": [], "notice": ""}
    if p["options"]["kind"] == "slides":
        p["options"].update(sound="silent", narration=True, title_card=False, same_voices=False, pictures="all", subtitles=bool((options or {}).get("subtitles")))
    ensure_dirs(pid)
    save(p)
    return p


def load(pid):
    f = folder(pid) / "project.json"
    with lock(pid):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except OSError:
            raise StudioError("This project can't be found.") from None
        except ValueError:
            raise StudioError("This project's file is damaged.") from None


def save(p):
    with lock(p["id"]):
        p["updated"] = time.time()
        write_json(folder(p["id"]) / "project.json", p)


class edit:
    """with edit(pid) as p: change p  -> saved, and never mixed up with another thread's change."""
    def __init__(self, pid):
        self.pid = pid

    def __enter__(self):
        lock(self.pid).acquire()
        try:
            self.p = load(self.pid)
        except BaseException:
            lock(self.pid).release()
            raise
        return self.p

    def __exit__(self, kind, *_):
        try:
            if kind is None:
                save(self.p)
        finally:
            lock(self.pid).release()


def listing():
    rows = []
    for d in projects_dir().iterdir():
        if ID.fullmatch(d.name) and (d / "project.json").is_file():
            try:
                p = load(d.name)
            except StudioError:
                continue
            all_shots = list(shots(p))
            thumb = next((s["image"] for _, s in all_shots if s.get("image")), "")
            rows.append({"id": p["id"], "title": p["title"] or "Untitled movie", "logline": p["logline"],
                         "updated": p.get("updated", 0), "stage": p["stage"], "scenes": len(p["scenes"]),
                         "shots": len(all_shots), "images": sum(bool(s.get("image")) for _, s in all_shots),
                         "clips": sum(bool(s.get("clip")) for _, s in all_shots), "films": len(p["films"]),
                         "thumb": thumb, "kind": p["options"].get("kind", "movie"), "aspect": p["options"]["aspect"], "autopilot": p["autopilot"]})
    return sorted(rows, key=lambda r: -r["updated"])


def samples():
    """Films made with this app that come with it, for looking around before anything is installed."""
    out = []
    for f in sorted((WEB / "samples").glob("*/project.json")):
        p = json.loads(f.read_text(encoding="utf-8"))
        rows = [s for _, s in shots(p)]
        out.append({"id": f.parent.name, "title": p["title"], "logline": p["logline"], "story": p["story"], "made": p.get("sample_made", ""), "seconds": p["films"][0]["seconds"],
                    "film": f"samples/{f.parent.name}/{p['films'][0]['file']}", "pictures": [f"samples/{f.parent.name}/{s['image']}" for s in rows]})
    return out


def open_sample(sid):
    """Copy a sample into the user's movies, so every step can be seen and changed."""
    src = next((d for d in (WEB / "samples").iterdir() if d.name == sid and (d / "project.json").is_file()), None) if (WEB / "samples").is_dir() else None
    if not src:
        raise StudioError("That example isn't here.")
    p = json.loads((src / "project.json").read_text(encoding="utf-8"))
    p["id"] = f"{slug(p['title'])}-{new_id()[:5]}"
    p.update(created=time.time(), autopilot=False, stage="done", notice="")
    shutil.copytree(src, folder(p["id"]))
    ensure_dirs(p["id"])
    save(p)
    return p["id"]


def delete(pid):
    """Moved to a trash folder inside the projects folder, not erased."""
    src = folder(pid)
    if not (src / "project.json").is_file():
        raise StudioError("This project can't be found.")
    trash = projects_dir() / ".trash"
    trash.mkdir(exist_ok=True)
    with lock(pid):
        shutil.move(str(src), str(trash / f"{pid}-{int(time.time())}"))


def shots(p):
    for scene in p["scenes"]:
        for shot in scene["shots"]:
            yield scene, shot


def find_shot(p, sid):
    for scene, shot in shots(p):
        if shot["id"] == sid:
            return scene, shot
    raise StudioError("That shot is no longer in the project.")


def find(rows, rid, what="item"):
    for r in rows:
        if r["id"] == rid:
            return r
    raise StudioError(f"That {what} is no longer in the project.")


def followers(p):
    """Shots that need no picture of their own: they start on the last frame of the shot before. Never more than two in a row, or faces drift."""
    out = set()
    if p["options"].get("pictures") != "few":
        return out
    for scene in p["scenes"]:
        run, before = 0, None
        for s in scene["shots"]:
            ok = before and s["characters"] and set(s["characters"]) <= set(before["characters"]) and "insert" not in s["framing"] and run < 2
            run = run + 1 if ok else 0
            if ok:
                out.add(s["id"])
            before = s
    return out


def label(p, sid):
    for i, scene in enumerate(p["scenes"], 1):
        for j, shot in enumerate(scene["shots"], 1):
            if shot["id"] == sid:
                return f"S{i:02d}_SH{j:02d}"
    return "S00_SH00"


def media(pid, rel):
    """A file inside this project; anything outside it is refused."""
    root = folder(pid).resolve()
    f = (root / (rel or "")).resolve()
    if not rel or root not in f.parents or not f.is_file():
        raise StudioError("That file can't be found.")
    return f


def size(p):
    return FORMATS[p["options"]["aspect"]][p["options"]["quality"]]


def public(p):
    p = copy.deepcopy(p)
    follow = followers(p)
    for _, s in shots(p):
        s["label"] = label(p, s["id"])
        s["follows"] = s["id"] in follow
    return p


def ensure_dirs(pid):
    for sub in ("cast", "images", "clips", "audio", "film"):
        (folder(pid) / sub).mkdir(parents=True, exist_ok=True)
    return Path(folder(pid))
