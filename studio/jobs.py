"""The work queue and the autopilot.

Three lanes run side by side: "gpu" (one job at a time, grouped by model so the card isn't reloaded for every shot),
"cloud" (Gemini, Claude, downloads) and "cpu" (voices, film). The queue is saved, so a restart carries on.
"""
import json
import random
import threading
import time
import traceback
import uuid

from . import catalog, director, film, finder, hardware, llm, media, models, services, store, voice
from .config import Cancelled, StudioError, Unreachable, data_dir, save_settings, settings, write_json
from .engines import comfy, freevideo, gemini, vulkan

ACTIVE = ("queued", "running")
KINDS = {"bible": "Planning the story", "scene": "Writing scene", "cast": "Drawing cast", "image": "Drawing picture",
         "video": "Making clip", "film": "Making the film", "pack": "Downloading models", "ollama": "Installing the AI director",
         "freevideo": "Installing the video engine", "kokoro": "Installing Kokoro voices", "comfy": "Installing ComfyUI",
         "ltx": "Installing fast clips (LTX-2.5)", "fasth3": "Installing the light video engine", "ideas": "Thinking of stories", "story": "Writing your story", "vulkan": "Installing the Vulkan engine", "test": "Testing the card", "model": "Installing a model"}
SETUP = ("kokoro", "ollama", "freevideo", "comfy", "ltx", "fasth3", "vulkan", "pack", "model")
LANES = ("gpu", "cloud", "cpu", "setup")
# rough seconds of work per second of video on an RTX 3060, until this computer has its own numbers
GUESS = {"freevideo": {"draft": 45, "balanced": 65, "quality": 110}, "fasth3": {"draft": 35, "balanced": 60, "quality": 110},
         "ltx": {"draft": 15, "balanced": 25, "quality": 44}, "comfy": {"draft": 45, "balanced": 65, "quality": 110},
         "vulkan": {"draft": 14, "balanced": 28, "quality": 75}}
# and rough seconds for everything else: one picture for each engine, one scene of script, one shot of the finished film
TAKES = {"image-freevideo": 60, "image-comfy": 25, "image-vulkan": 25, "image-gemini": 15, "image-manual": 0, "bible": 60, "scene": 50, "ideas": 60,
         "story": 60, "shot-film": 5, "test": 90}
COMFY = ("comfy", "ltx", "fasth3")          # clip engines that run inside ComfyUI


class Ctx:
    def __init__(self, queue, job):
        self.queue, self.job, self.label = queue, job, job["title"]
        self.ext = dict(job.get("ext") or {})

    def progress(self, fraction, text="", left=None):
        if fraction is not None:
            self.job["progress"] = round(max(0.0, min(1.0, fraction)), 3)
            self.job["left"] = None if left is None else round(left)
            self.job["seen"] = time.time()
        if text:
            self.job["note"] = text

    def cancelled(self):
        return self.job.get("stop", False) or self.queue.closing

    def remember(self, **ids):
        self.ext.update(ids)
        self.job["ext"] = dict(self.ext)
        self.queue.save()


class Part:
    """One of several pictures in the same job."""
    def __init__(self, ctx, i, n):
        self.ctx, self.i, self.n, self.cancelled = ctx, i, n, ctx.cancelled

    def progress(self, fraction, text="", left=None):
        self.ctx.progress(None if fraction is None else (self.i + fraction) / self.n, f"Version {self.i + 1} of {self.n}. {text}")

    def __getattr__(self, name):
        return getattr(self.ctx, name)


def image_engine(o=None):
    if o and o.get("drawn_by") in ("hand", "none"):
        return "manual"
    want = settings()["image_engine"]
    if want != "auto":
        return want
    if services.fv_installed() and settings()["fv_images_ok"] or freevideo.status().get("running"):
        return "freevideo"
    if services.comfy_installed() and services.klein_ready() or comfy.status().get("running"):
        return "comfy"
    if services.vulkan_installed():
        return "vulkan"
    return "gemini" if settings()["gemini_key"] else "manual"


def video_engine(o=None):
    """Who makes the clips. Left to choose, the fast engine does the work, and FreeVideo does High quality and fixed voices."""
    want = settings()["video_engine"]
    if want != "auto":
        return want
    fv = services.fv_installed() or freevideo.status().get("running")
    if fv and o and (o["quality"] == "quality" or (o["same_voices"] and o["sound"] == "model")):
        return "freevideo"
    if services.comfy_installed() and services.pack_ready("ltx"):
        return "ltx"
    if fv:
        return "freevideo"
    if services.comfy_installed() and services.pack_ready("fasth3"):
        return "fasth3"
    if comfy.status().get("running") and (settings()["comfy_video_model"] == "custom" or services.pack_ready("h3")):
        return "comfy"
    if services.vulkan_installed():
        return "vulkan"
    if hardware.report()["level"] in ("full", "comfy", "vulkan"):
        raise StudioError("The video engine isn't installed yet. Open Setup and install it, then press Autopilot. "
                          "To use moving stills on purpose, choose that in Settings.")
    return "motion"


def app_of(engine):
    return "comfy" if engine in COMFY else engine


class Queue:
    def __init__(self):
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.file = data_dir() / "jobs.json"
        self.closing = False
        self.family = None
        self.last_error = {}
        self.times = {}
        self.jobs = []
        try:
            self.jobs = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            self.times = json.loads((data_dir() / "timings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        for j in self.jobs:
            if j["status"] == "running":
                j["status"], j["note"] = "queued", "Carrying on after a restart"
        self.threads = []

    def start(self):
        for lane in LANES:
            t = threading.Thread(target=self._work, args=(lane,), name=lane, daemon=True)
            t.start()
            self.threads.append(t)

    def close(self, wait=8):
        with self.lock:
            self.closing = True
            self.wake.notify_all()
        for t in self.threads:
            t.join(wait)

    def save(self):
        with self.lock:
            done = [j for j in self.jobs if j["status"] not in ACTIVE]
            for j in done[:-150]:
                self.jobs.remove(j)
            write_json(self.file, self.jobs)

    def add(self, kind, pid="", target="", title="", expect=0, **data):
        lane = "cpu" if kind == "film" else "setup" if kind in SETUP else "gpu"
        s = settings()
        if (kind in ("bible", "scene", "ideas", "story") and s["director"] != "ollama") or (kind in ("cast", "image") and s["image_engine"] == "gemini"):
            lane = "cloud"
        with self.lock:
            for j in self.jobs:
                if j["status"] in ACTIVE and (j["kind"], j["pid"], j["target"]) == (kind, pid, target):
                    return j
            j = {"id": uuid.uuid4().hex[:10], "kind": kind, "pid": pid, "target": target, "lane": lane, "data": data,
                 "title": title or KINDS[kind], "status": "queued", "progress": 0, "note": "", "error": "", "tries": 0,
                 "added": time.time(), "started": 0, "ended": 0, "expect": expect}
            self.jobs.append(j)
            self.save()
            self.wake.notify_all()
            return j

    def cancel(self, jid=None, pid=None):
        with self.lock:
            for j in self.jobs:
                if j["status"] in ACTIVE and (j["id"] == jid or (pid and j["pid"] == pid)):
                    if j["status"] == "queued":
                        j.update(status="cancelled", ended=time.time())
                    else:
                        j["stop"], j["note"] = True, "Stopping"
            self.save()

    def pause(self, on):
        """Finish what is running, then wait. Downloads go on."""
        save_settings({"paused": bool(on)})
        with self.lock:
            self.wake.notify_all()

    def first(self, jid):
        with self.lock:
            j = next((j for j in self.jobs if j["id"] == jid and j["status"] == "queued"), None)
            if not j:
                raise StudioError("That one isn't waiting any more.")
            for x in self.jobs:
                x.pop("first", None)
            same = [x for x in self.jobs if x["status"] == "queued" and x["lane"] == j["lane"]]
            j["first"], j["added"] = True, min(x["added"] for x in same) - 0.001
            self.jobs.remove(j)
            self.jobs.insert(min((self.jobs.index(x) for x in same if x is not j), default=len(self.jobs)), j)
            self.save()

    def retry(self, jid):
        """Do a failed or stopped job again, and let its film carry on afterwards."""
        with self.lock:
            j = next((j for j in self.jobs if j["id"] == jid and j["status"] in ("failed", "cancelled")), None)
            if not j:
                raise StudioError("That one is no longer in the list.")
            if any(x["status"] in ACTIVE and (x["kind"], x["pid"], x["target"]) == (j["kind"], j["pid"], j["target"]) for x in self.jobs):
                raise StudioError("This is already in the queue.")
        if j["pid"]:
            with store.edit(j["pid"]) as p:
                p.setdefault("failed", {}).pop(j["target"], None)
                p["notice"], p["autopilot"] = "", True
            self.last_error.pop(j["pid"], None)
        with self.lock:
            self.jobs.remove(j)
            j.update(status="queued", error="", note="", progress=0, tries=0, started=0, ended=0, added=time.time())
            j.pop("ext", None)
            self.jobs.append(j)
            self.save()
            self.wake.notify_all()

    def clear(self):
        """Forget finished work in the list. Films stay."""
        with self.lock:
            self.jobs[:] = [j for j in self.jobs if j["status"] in ACTIVE]
            self.save()

    def active(self, pid):
        with self.lock:
            return [j for j in self.jobs if j["pid"] == pid and j["status"] in ACTIVE]

    def view(self):
        with self.lock:
            rows, ahead, now = [], dict.fromkeys(LANES, 0), time.time()
            for j in sorted(self.jobs[-120:], key=lambda j: j["status"] != "running"):
                r = {k: v for k, v in j.items() if k not in ("data", "ext", "stop", "seen", "expect")}
                if j["status"] in ACTIVE:
                    r["progress"], r["left"] = self.pace(j, now)
                    r["wait"] = ahead[j["lane"]] if j["status"] == "queued" else 0
                    ahead[j["lane"]] += r["left"] or 0
                rows.append((j["added"], r))
            return [r for _, r in sorted(rows, key=lambda x: x[0])]

    @staticmethod
    def pace(j, now):
        """(how far, seconds left). What the engine says comes first, then its own speed so far, then how long such jobs usually take."""
        f, expect = j["progress"], j.get("expect") or 0
        if j["status"] != "running":
            return 0, round(expect) or None
        spent, since = now - j["started"], now - (j.get("seen") or now)
        if j.get("left") is not None:
            return f, max(1, round(j["left"] - since))
        if j["lane"] == "setup":
            return f, None
        guess = expect - spent
        if f >= 0.1:
            pace = max(1.0, (spent - since) / f * (1 - f) - since)
            guess = pace if not expect or f > 0.5 else 2 * f * pace + (1 - 2 * f) * max(1.0, guess)
        elif expect:                    # still loading: move with the clock, but never claim to be nearly done
            f = max(f, min(0.9, spent / expect))
        return round(f, 3), max(1, round(guess)) if expect or f >= 0.1 else None

    def takes(self, key):
        """(seconds such a job usually takes, whether that was measured here)"""
        rows = self.times.get(key)
        if rows:
            return sorted(rows)[len(rows) // 2], True
        g = hardware.report()["gpu"] or {}
        return TAKES.get(key, 0) * ((g.get("slower") or 1) if key.startswith("image-") and key not in ("image-gemini", "image-manual") else 1), False

    def learn(self, key, secs):
        with self.lock:
            rows = self.times.setdefault(key, [])
            rows.append(round(secs, 1))
            del rows[:-15]
            write_json(data_dir() / "timings.json", self.times)

    def forecast(self, p):
        """The whole film: how far it is and how long the computer still needs. Waiting for the user isn't counted."""
        o, shots = p["options"], [s for _, s in store.shots(p)]
        scenes, per = director.plan_size(o)
        scenes = len(p["scenes"]) or scenes
        written = sum(bool(sc["shots"]) for sc in p["scenes"])
        coming = max(0, scenes - written) * per         # shots that aren't written yet
        follow, drawn = store.followers(p), f"image-{image_engine(o)}"
        (bible, a), (scene, b), (pic, c), (cut, d) = (self.takes(k) for k in ("bible", "scene", drawn, "shot-film"))
        rate, e = self.rate(o)
        deck, wordy = o.get("kind") == "slides", o.get("drawn_by") == "none"
        people = p["characters"] or ([] if deck else [{"image": ""}] * 3)
        need = [] if wordy else [s for s in shots if s["id"] not in follow]
        part = 0 if wordy else 0.6 if o.get("pictures") == "few" else 1
        moving = [s for s in shots if s["animate"]]
        clips = sum(s["seconds"] for s in moving) + (coming * 6 if not deck or o.get("moving") else 0)
        rows = {"script": (bible + scenes * scene, bible * bool(p["scenes"]) + written * scene),
                "pictures": ((len(people) + len(need) + coming * part) * pic, (sum(bool(x["image"]) for x in people) + sum(bool(s["image"]) for s in need)) * pic),
                "clips": (clips * rate, sum(s["seconds"] for s in moving if s["clip"]) * rate),
                "film": ((len(shots) + coming) * cut, (len(shots) + coming) * cut * (p["stage"] == "done"))}
        if o.get("budget"):
            rows["clips"] = (min(rows["clips"][0], o["budget"] * 60), min(rows["clips"][1], o["budget"] * 60))
        total, done = sum(t for t, _ in rows.values()), sum(x for _, x in rows.values())
        now = time.time()
        for j in self.active(p["id"]):
            if j["status"] == "running":
                f, left = self.pace(j, now)
                done += f * (j.get("expect") or 0)
        left = 0 if p["stage"] == "done" else max(0, total - done)
        return {"left": round(left), "done": round(min(1.0 if p["stage"] == "done" else 0.99, done / total), 3) if total else 0,
                "measured": bool(e and (c or not pic or all(s["image"] for s in need))), "parts": {k: round(max(0, t - x)) for k, (t, x) in rows.items()}}

    def estimate(self, p):
        """Seconds of work left for this film's clips, from this computer's own speed once it is known."""
        rate, measured = self.rate(p["options"])
        left = sum(s["seconds"] for _, s in store.shots(p) if s["animate"] and not s["clip"])
        return {"seconds": round(left * rate), "measured": measured}

    def rate(self, o):
        """(seconds of work per second of video, whether this computer measured it)"""
        try:
            engine = video_engine(o)
        except StudioError:
            engine = {"full": "freevideo", "vulkan": "vulkan"}.get(hardware.report()["level"], "fasth3")
        if engine == "motion":
            return 0, True
        rows = self.times.get(f"{engine}-{o['quality']}", [])
        if rows:
            return sorted(rows)[len(rows) // 2], True
        return GUESS[engine][o["quality"]] * ((hardware.report()["gpu"] or {}).get("slower") or 1), False

    def fit(self, pid):
        """Keep the clips within the time the user allowed: the shots that matter least become moving pictures."""
        with self.lock, store.edit(pid) as p:
            if not p["options"].get("budget"):
                return
            rate, _ = self.rate(p["options"])
            left = p["options"]["budget"] * 60 - p.get("clip_work", 0)
            rows = [(sc, s) for sc, s in store.shots(p) if s["animate"] and not s["clip"]]
            first = next((s["id"] for _, s in store.shots(p)), "")
            # people talking first (lips must move), then the opening shot, then each scene's first shot
            rows.sort(key=lambda r: -(4 * bool(r[1]["lines"]) + 3 * (r[1]["id"] == first) + (r[1] is r[0]["shots"][0])))
            for _, s in rows:
                left -= s["seconds"] * rate
                if left < 0 and rate:
                    s["animate"], s["cut_for_time"] = False, True
                    for j in self.jobs:
                        if j["pid"] == pid and j["kind"] == "video" and j["target"] == s["id"] and j["status"] == "queued":
                            j.update(status="cancelled", note="Left as a moving picture to stay within your time", ended=time.time())

    # ---- workers -------------------------------------------------------------------------------------------
    def _family(self, j):
        return {"bible": "director", "scene": "director", "ideas": "director", "story": "director", "cast": "image", "image": "image", "test": "image", "video": "video"}.get(j["kind"], j["kind"])

    def _next(self, lane):
        if lane != "setup" and settings()["paused"]:
            return None
        rows = [j for j in self.jobs if j["status"] == "queued" and j["lane"] == lane]
        first = next((j for j in rows if j.get("first")), None)
        if first:
            return first
        if lane == "gpu" and rows:
            return next((j for j in rows if self._family(j) == self.family), rows[0])
        return rows[0] if rows else None

    def _work(self, lane):
        while True:
            with self.lock:
                j = None if self.closing else self._next(lane)
                while j is None:
                    if self.closing:
                        return
                    self.wake.wait(5)
                    j = None if self.closing else self._next(lane)
                j.update(status="running", started=time.time(), error="", progress=0, left=None, seen=0)
                j.pop("first", None)
                self.save()
            self._do(j, lane)

    def _do(self, j, lane):
        ctx, retry, hard, resumed = Ctx(self, j), False, False, bool(j.get("ext"))
        try:
            if lane == "gpu":
                self._make_room(self._family(j))
                if j["kind"] in ("cast", "image", "video"):
                    self._cool(ctx)
            if j["kind"] in ("bible", "scene", "ideas", "story") and settings()["director"] == "ollama":
                services.ensure("ollama", ctx)
            getattr(self, "do_" + j["kind"])(j, ctx)
            if not resumed:
                secs = time.time() - j["started"]
                if j["kind"] in ("bible", "scene", "ideas", "story"):
                    self.learn(j["kind"], secs)
                elif j["kind"] in ("cast", "image"):
                    self.learn(f"image-{image_engine()}", secs)
            j.update(status="done", progress=1)
            self.last_error.pop(j["pid"], None)
        except Cancelled:
            if self.closing:                # the app is closing: finish this one next time
                j.update(status="queued", note="Waiting to carry on")
                self.save()
                return
            j["status"] = "cancelled"
        except Exception as e:              # noqa: BLE001 - every failure must reach the user, not kill the worker
            if not isinstance(e, StudioError):
                with (data_dir() / "errors.log").open("a", encoding="utf-8") as f:
                    f.write(time.strftime("%F %T ") + j["kind"] + "\n" + traceback.format_exc() + "\n")
            j["error"] = str(e) or type(e).__name__
            hard = isinstance(e, Unreachable)
            j["tries"] += 1
            retry = j["kind"] in ("image", "cast", "video") and j["tries"] < 2 and not hard and "Settings" not in j["error"] and "Setup" not in j["error"]
            j["status"] = "queued" if retry else "failed"
            j.pop("ext", None)              # a retry is a new job for the engine
            if retry:
                j["note"] = "Trying once more: " + j["error"][:160]
        j.pop("stop", None)
        j["ended"] = time.time()
        self.save()
        if j["kind"] in SETUP:
            self.advance_all()
        if j["pid"] and not retry:
            try:
                self._after(j, hard)
            except StudioError:
                pass                        # the project was deleted meanwhile
            except Exception:               # noqa: BLE001
                traceback.print_exc()

    def _make_room(self, family):
        """8 GB holds one model at a time: free the last one before a different kind of work starts."""
        before, self.family = self.family, family
        if family == before or not settings()["free_vram_between_stages"]:
            return
        if family != "director":
            llm.release()
        if before in ("image", "video"):
            freevideo_up, comfy_up = freevideo.status().get("running"), comfy.status().get("running")
            try:
                apart = app_of(image_engine()) != app_of(video_engine())
            except StudioError:
                apart = True
            if family == "director" or apart:
                if freevideo_up:
                    freevideo.release()
                if comfy_up:
                    comfy.release()

    def _cool(self, ctx):
        """Let a hot card rest between jobs. Server cards without their own fan need this most."""
        s, began = settings(), time.time()
        while s["cool_down"]:
            g = hardware.pick(hardware.gpus(True))
            goal = s["max_temp"] if time.time() - began < 1 else s["max_temp"] - 12
            if not g or g["temp"] < goal or time.time() - began > 600:
                return
            if ctx.cancelled():
                raise Cancelled()
            ctx.progress(None, f"The graphics card is {g['temp']} °C. Letting it cool down")
            time.sleep(3)

    def _after(self, j, hard):
        pid = j["pid"]
        if j["status"] == "failed":
            same = self.last_error.get(pid) == j["error"]
            self.last_error[pid] = j["error"]
            if hard or same or j["kind"] in ("bible", "scene", "film", "cast"):
                self.cancel(pid=pid)
                with store.edit(pid) as p:
                    p["autopilot"], p["notice"] = False, f"{j['title']} stopped. {j['error']}"
                return
            with store.edit(pid) as p:
                p.setdefault("failed", {})[j["target"]] = j["error"]
        elif j["status"] == "cancelled":
            return
        if j["kind"] == "video":
            self.fit(pid)
        self.advance(pid)

    # ---- the work ------------------------------------------------------------------------------------------
    def do_bible(self, j, ctx):
        p = store.load(j["pid"])
        b = director.write_bible(p, lambda n: ctx.progress(min(0.95, n / 7000), "Creating the cast, places and scenes"), ctx.cancelled)
        with store.edit(j["pid"]) as p:
            director.apply_bible(p, b)

    def do_scene(self, j, ctx):
        p = store.load(j["pid"])
        scene = store.find(p["scenes"], j["target"], "scene")
        rows = director.write_shots(p, scene, lambda n: ctx.progress(min(0.95, n / 6000), "Writing shots and dialogue"), ctx.cancelled,
                                    j["data"].get("note", ""))
        with store.edit(j["pid"]) as p:
            store.find(p["scenes"], j["target"], "scene")["shots"] = rows
            p["script_ok"] = p["script_ok"] and not j["data"].get("note")

    def _draw(self, ctx, prompt, refs, p, seed, stem):
        engine = image_engine(p["options"])
        if engine == "manual" and image_engine() != "manual":
            engine = image_engine()             # asked for by hand in a film whose pictures the user brings
        if engine == "manual":
            raise StudioError("Pictures are set to be made by hand: use the Gemini tab, or choose an engine in Settings.")
        services.ensure(engine, ctx)
        o = p["options"]
        # small cards draw no bigger than the clip needs
        w, h = vulkan.picture_size(o["aspect"], o["quality"]) if engine == "vulkan" else store.FORMATS[o["aspect"]]["quality"]
        tmp = store.ensure_dirs(p["id"]) / "images" / f"{stem}.new"
        try:
            {"freevideo": freevideo, "comfy": comfy, "gemini": gemini, "vulkan": vulkan}[engine].image(ctx, prompt, refs, w, h, seed, tmp, **({"faces": o.get("kind") != "slides"} if engine == "vulkan" else {}))
            return tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)

    def do_cast(self, j, ctx):
        p = store.load(j["pid"])
        c = store.find(p["characters"], j["target"], "character")
        seed = random.randrange(2**31)
        data = self._draw(ctx, director.cast_prompt(p, c), [], {**p, "options": {**p["options"], "aspect": "16:9"}}, seed, c["id"])
        self.set_picture(j["pid"], j["target"], data, seed)

    def do_image(self, j, ctx):
        p = store.load(j["pid"])
        scene, s = store.find_shot(p, j["target"])
        engine = image_engine()
        refs = [] if engine == "comfy" and settings()["comfy_image_model"] == "zimage" else director.image_refs(p, scene, s)
        prompt, files, n = director.image_prompt(p, scene, s, refs), [store.media(p["id"], f) for f, _ in refs], j["data"].get("more", 0)
        for i in range(max(1, n)):
            part = Part(ctx, i, n) if n else ctx
            seed = random.randrange(2**31)
            data = self._draw(part, prompt, files, p, seed, s["id"])
            if n:                       # more to choose from: the picture in use stays until the user takes another
                media.add_picture(data, store.ensure_dirs(p["id"]) / "images" / s["id"])
            else:
                self.set_picture(j["pid"], j["target"], data, seed)

    def set_picture(self, pid, target, data, seed=0):
        """Used by every engine and by pictures the user brings in."""
        root = store.ensure_dirs(pid)
        p = store.load(pid)
        cast = next((c for c in p["characters"] if c["id"] == target), None)
        if not cast:
            store.find_shot(p, target)
        f = media.add_picture(data, root / ("cast" if cast else "images") / target)
        rel = f.relative_to(root).as_posix()
        with store.edit(pid) as p:
            c = next((c for c in p["characters"] if c["id"] == target), None)
            if c:
                c["image"], c["seed"] = rel, seed
            else:
                scene, s = store.find_shot(p, target)
                old = s["image"]
                s.update(image=rel, seed=seed, clip="", clip_kind="", clip_seconds=0)     # the old clip showed the old picture
                loc = store.find(p["locations"], scene["location"], "location")
                if (not loc["image"] and "wide" in s["framing"]) or (old and loc["image"] == old):
                    loc["image"] = rel
            p.get("failed", {}).pop(target, None)
        return rel

    def versions(self, pid, target):
        """Every picture ever made for this shot or character, newest first."""
        root = store.folder(pid)
        rows = [f for d in ("images", "cast") for f in (root / d).glob(f"{target}-*") if f.suffix in (".png", ".jpg", ".webp")]
        return [f.relative_to(root).as_posix() for f in sorted(rows, key=lambda f: -f.stat().st_mtime)]

    def use_version(self, pid, target, rel):
        if rel not in self.versions(pid, target):
            raise StudioError("That picture isn't here any more.")
        with store.edit(pid) as p:
            c = next((c for c in p["characters"] if c["id"] == target), None)
            if c:
                c["image"] = rel
                return
            scene, s = store.find_shot(p, target)
            loc, old = store.find(p["locations"], scene["location"], "location"), s["image"]
            if old != rel:
                s.update(image=rel, clip="", clip_kind="", clip_seconds=0)
                if old and loc["image"] == old:
                    loc["image"] = rel

    def do_video(self, j, ctx):
        p = store.load(j["pid"])
        scene, s = store.find_shot(p, j["target"])
        if not s["image"]:
            raise StudioError("This shot needs its picture first.")
        o, resumed = p["options"], bool(ctx.ext)
        engine = video_engine(o)
        root = store.ensure_dirs(p["id"])
        services.ensure(app_of(engine), ctx)
        w, h = comfy.ltx_size(o["aspect"], o["quality"]) if engine == "ltx" else vulkan.size(o["aspect"], o["quality"]) if engine == "vulkan" else store.size(p)
        if engine in ("comfy", "fasth3") and o["quality"] == "quality" and s["seconds"] > 5.2:
            w, h = store.FORMATS[o["aspect"]]["balanced"]       # 8 GB can't hold a longer clip at full size
        picture = store.media(p["id"], s["image"])
        out = root / "clips" / f"{s['id']}-{int(time.time())}.mp4"
        seed = random.randrange(2**31)
        if engine == "motion":
            media.still_clip(picture, out, s["seconds"], *store.size(p), director.MOVE.get(s["camera"], "push_in"),
                             ctx.cancelled, lambda f: ctx.progress(f, "Moving the camera over the still"))
        else:
            first = media.fit_picture(picture, root / "images" / f"{s['id']}.first.png", w, h)
            refs, voices = [], []
            if engine == "freevideo" and o["same_voices"] and o["sound"] == "model":
                speakers = {x["speaker"] for x in s["lines"]}
                voices = [c for c in p["characters"] if c["id"] in speakers and c["voice_file"]][:3]
                if voices:
                    refs = [c for c in p["characters"] if c["id"] in s["characters"] and c["image"]][:3]
            silent = {**p, "options": {**o, "sound": "silent"}}
            prompt = director.ltx_prompt(p, scene, s) if engine == "ltx" else director.ltx_prompt(silent, scene, s) if engine == "vulkan" else \
                director.video_prompt(p, scene, s, [c["id"] for c in refs], [c["id"] for c in voices])
            began = time.time()
            tmp = out.with_suffix(".new.mp4")
            try:
                {"freevideo": freevideo, "vulkan": vulkan}.get(engine, comfy).video(
                    ctx, prompt, first, w, h, min(5.0, s["seconds"]) if s.get("slide") else s["seconds"], seed, tmp,
                    refs=[store.media(p["id"], c["image"]) for c in refs], voices=[store.media(p["id"], c["voice_file"]) for c in voices],
                    **({"model": engine} if engine in COMFY else {}))
                info = media.probe(tmp)
                if not info["width"] or info["seconds"] < 0.5:
                    raise StudioError("The clip came back empty.")
                tmp.replace(out)
            finally:
                tmp.unlink(missing_ok=True)
                first.unlink(missing_ok=True)
            work = time.time() - began
            if not resumed:
                self.learn(f"{engine}-{o['quality']}", work / info["seconds"])
        rel, secs = out.relative_to(root).as_posix(), media.probe(out)["seconds"]
        with store.edit(p["id"]) as p:
            _, s = store.find_shot(p, j["target"])
            s.update(clip=rel, clip_kind="motion" if engine == "motion" else "ai", clip_seconds=round(secs, 2), mute=engine == "vulkan")
            p["clip_work"] = round(p.get("clip_work", 0) + (0 if engine == "motion" else work))
            p.get("failed", {}).pop(j["target"], None)
        if engine == "freevideo" and o["same_voices"] and o["sound"] == "model":
            self._keep_voice(p["id"], s)

    def _keep_voice(self, pid, s):
        """The first clip where somebody talks alone becomes their voice for the rest of the film."""
        who = {x["speaker"] for x in s["lines"]}
        if len(who) != 1:
            return
        cid = who.pop()
        if store.find(store.load(pid)["characters"], cid)["voice_file"]:
            return
        rel = f"audio/voice-{cid}.wav"
        media.voice_sample(store.media(pid, s["clip"]), store.folder(pid) / rel)
        with store.edit(pid) as p:
            store.find(p["characters"], cid)["voice_file"] = rel

    def do_film(self, j, ctx):
        if any(s["narration"] or s["lines"] for _, s in store.shots(store.load(j["pid"]))) and not voice.ready():
            p = store.load(j["pid"])
            if p["options"]["narration"] or p["options"]["sound"] == "kokoro" or any(
                    s["lines"] and s["clip_kind"] != "ai" for _, s in store.shots(p)) and p["options"]["sound"] == "model":
                voice.download(ctx.progress, ctx.cancelled)
        began = time.time()
        r = film.build(store.load(j["pid"]), ctx, j["data"].get("part", 0))
        self.learn("shot-film", (time.time() - began) / max(1, r["shots"]))
        with store.edit(j["pid"]) as p:
            p["films"].insert(0, r)
            p["stage"], p["autopilot"] = "done", False
            p["notice"] = "" if p["options"].get("kind") == "slides" else (f"{r['stills']} of {r['shots']} shots are moving stills, not AI video." if r["stills"] else "") + \
                          (f" {r['skipped']} shots without a picture were left out." if r["skipped"] else "")

    def do_model(self, j, ctx):
        catalog.install(j["target"], ctx)

    def do_pack(self, j, ctx):
        models.get_pack(j["target"], ctx.progress, ctx.cancelled)

    def do_kokoro(self, j, ctx):
        voice.download(ctx.progress, ctx.cancelled)

    def do_freevideo(self, j, ctx):
        services.install_freevideo(ctx)

    def do_comfy(self, j, ctx):
        services.install_comfy(ctx)

    def do_ltx(self, j, ctx):
        services.install_comfy(ctx, "ltx")

    def do_fasth3(self, j, ctx):
        services.install_comfy(ctx, "fasth3")

    def do_vulkan(self, j, ctx):
        services.install_vulkan(ctx)

    def do_story(self, j, ctx):
        finder.write(j["data"]["ask"], ctx)

    def do_test(self, j, ctx):
        """One small picture, to see that this card really works and how fast it is."""
        engine = image_engine()
        if engine in ("manual", "gemini"):
            raise StudioError("Install a picture engine in Setup first.")
        out, began = data_dir() / "card-test.png", time.time()
        services.ensure(engine, ctx)
        {"freevideo": freevideo, "comfy": comfy, "vulkan": vulkan}[engine].image(
            ctx, "Photorealistic portrait of a smiling Nigerian market woman in a blue headwrap, morning light, shallow depth of field", [], 512, 512, 7, out)
        write_json(data_dir() / "card-test.json", {"seconds": round(time.time() - began), "engine": engine, "at": time.time(),
                                                   "card": (hardware.report()["gpu"] or {}).get("name", "")})

    def do_ideas(self, j, ctx):
        finder.ideas(j["target"], ctx)

    def do_ollama(self, j, ctx):
        services.install_ollama(ctx)

    # ---- autopilot -----------------------------------------------------------------------------------------
    def make(self, pid, what, targets=None, note=""):
        """Queue one kind of work; without targets, everything of that kind that is still missing."""
        p = store.load(pid)
        n = 0
        if what == "clips" and not targets:
            self.fit(pid)
            self.hand_on(pid)
            p = store.load(pid)
        pic, script = self.takes(f"image-{image_engine(p['options'])}")[0], self.takes("scene")[0]
        rate = self.rate(p["options"])[0] if what == "clips" else 0
        follow = store.followers(p)
        deck = p["options"].get("kind") == "slides"
        if what == "bible":
            self.add("bible", pid, title="Planning the presentation" if deck else "", expect=self.takes("bible")[0])
            return 1
        if what == "scenes":
            for i, sc in enumerate(p["scenes"], 1):
                if sc["id"] in targets if targets else not sc["shots"]:
                    self.add("scene", pid, sc["id"], f"Writing {'part' if deck else 'scene'} {i}", expect=script, note=note)
                    n += 1
        if what in ("cast", "images"):
            for c in p["characters"]:
                if c["id"] in targets if targets else not c["image"]:
                    self.add("cast", pid, c["id"], f"Drawing {c['name']}", expect=pic)
                    n += 1
        if what == "images":
            for _, s in store.shots(p):
                if s["id"] in targets if targets else not s["image"] and s["id"] not in follow:
                    self.add("image", pid, s["id"], f"Picture {store.label(p, s['id'])}", expect=pic)
                    n += 1
        if what == "more" and targets:
            _, s = store.find_shot(p, targets[0])
            self.add("image", pid, s["id"], f"More versions of {store.label(p, s['id'])}", expect=pic * 3, more=3)
            n = 1
        if what == "clips":
            for _, s in store.shots(p):
                if s["image"] and (s["id"] in targets if targets else s["animate"] and not s["clip"]):
                    self.add("video", pid, s["id"], f"Clip {store.label(p, s['id'])}", expect=s["seconds"] * rate)
                    n += 1
        if what == "film":
            self.add("film", pid, str(targets or 0), ("Making the presentation" if deck else "Making the film") + (f", part {targets}" if targets else ""), part=int(targets or 0),
                     expect=self.takes("shot-film")[0] * sum(1 for _ in store.shots(p)))
            n = 1
        return n

    def hand_on(self, pid):
        """Give each shot that carries on its first frame, once the shot before it is finished."""
        p = store.load(pid)
        follow, failed, before = store.followers(p), p.get("failed") or {}, None
        for _, s in store.shots(p):
            if s["id"] in follow and not s["image"]:
                tmp = store.ensure_dirs(pid) / "images" / f"{s['id']}.last.png"
                try:
                    if before["clip"] and before["clip_kind"] == "ai":
                        media.last_frame(store.media(pid, before["clip"]), tmp)
                        data = tmp.read_bytes()
                    elif before["image"] and (not before["animate"] or before["clip"] or before["id"] in failed):
                        data = store.media(pid, before["image"]).read_bytes()
                    else:
                        before = s
                        continue
                    s["image"] = self.set_picture(pid, s["id"], data)
                finally:
                    tmp.unlink(missing_ok=True)
            before = s

    def autopilot(self, pid, on=True):
        with store.edit(pid) as p:
            p["autopilot"], p["notice"], p["failed"] = on, "", {}
        self.last_error.pop(pid, None)
        if on:
            self.advance(pid)
        else:
            self.cancel(pid=pid)

    def installing(self, *kinds):
        with self.lock:
            return any(j["kind"] in kinds and j["status"] in ACTIVE for j in self.jobs)

    def advance_all(self):
        """A new engine is ready: films that were waiting for it carry on."""
        for row in store.listing():
            if row["autopilot"]:
                try:
                    self.advance(row["id"])
                except StudioError:
                    pass

    def _must_wait(self, go):
        """The engine this step needs is still being installed."""
        if go[0] in ("bible", "scenes"):
            return settings()["director"] == "ollama" and self.installing("ollama") and not llm.ollama_models()
        if go[0] == "clips" and settings()["video_engine"] == "auto":
            try:
                video_engine()
            except StudioError:
                return self.installing("freevideo", "ltx", "fasth3", "vulkan")
        return False

    def advance(self, pid):
        """Look at the film and start whatever comes next. Safe to call at any time."""
        with self.lock, store.lock(pid):
            p = store.load(pid)
            if not p["autopilot"] or self.active(pid):
                return
            if p["images_ok"] or not p["options"]["approve_images"]:
                self.fit(pid)
                self.hand_on(pid)
                p = store.load(pid)
            follow, by = store.followers(p), image_engine(p["options"])
            shots, failed = [s for _, s in store.shots(p)], p.get("failed") or {}
            stage, notice, go = "script", "", None
            if not p["scenes"]:
                go = ("bible",)
            elif any(not sc["shots"] for sc in p["scenes"]):
                go = ("scenes",)
            elif p["options"]["approve_script"] and not p["script_ok"]:
                stage = "review_script"
            elif services.lost() and by == "manual" and p["options"]["drawn_by"] == "auto" and settings()["image_engine"] == "auto":
                stage, notice = "stuck", f"Your models are on disk {services.lost()}, which isn't connected. Plug it in, then press Carry on."
            elif p["options"]["drawn_by"] != "none" and ((by != "manual" or p["options"]["drawn_by"] != "hand") and any(not c["image"] for c in p["characters"]) or any(not s["image"] and s["id"] not in follow for s in shots)):
                stage = "images"
                if [s for s in shots if not s["image"] and s["id"] in failed]:
                    stage, notice = "stuck", "Some pictures couldn't be made. Change their prompts or add your own, then press Autopilot again."
                elif by == "manual" and p["options"]["drawn_by"] != "hand" and settings()["image_engine"] == "auto" and self.installing("freevideo", "comfy", "vulkan"):
                    notice = "Waiting for the picture engine to finish installing. You can also bring pictures from Gemini now."
                elif by == "manual":
                    stage, notice = "gemini", "Waiting for your pictures. Open the Gemini tab, make them there and bring them back; the film then carries on by itself."
                else:
                    go = ("images",)
            elif p["options"]["approve_images"] and not p["images_ok"] and p["options"]["drawn_by"] != "none":
                stage = "review_images"
            else:
                left = [s["id"] for s in shots if s["animate"] and not s["clip"] and s["id"] not in failed and s["image"]]
                lost = [s for s in shots if s["animate"] and not s["clip"] and s["id"] in failed]
                if left:
                    stage, go = "clips", ("clips", left)
                elif lost and not settings()["still_fallback"]:
                    stage, notice = "stuck", f"{len(lost)} clips couldn't be made. Click Retry on them."
                else:
                    stage, go = "film", ("film",)
            if go and self._must_wait(go):
                go, notice = None, "Waiting for the engine to finish installing. The film then carries on by itself."
            with store.edit(pid) as p:
                p["stage"], p["notice"] = stage, notice
                if stage == "stuck":
                    p["autopilot"] = False
            if go:
                self.make(pid, *go)
