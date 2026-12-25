"""The workflow page: how a story becomes a film here, which engine does each step, and whether every connection works."""
import copy
import json
import re

from . import llm, media, services, store, voice
from .config import StudioError, data_dir, save_settings, settings, write_json
from .engines import comfy, freevideo, vulkan

LINKS = [["story", "director"], ["director", "pictures"], ["director", "voices"], ["pictures", "clips"], ["clips", "film"], ["voices", "film"], ["film", "watch"]]
NAMES = {"ollama": "This computer (Ollama)", "gemini": "Gemini", "claude": "Claude", "freevideo": "FreeVideo", "comfy": "ComfyUI", "vulkan": "Vulkan engine", "ltx": "Fast clips (LTX-2.5)",
         "fasth3": "Light video engine (FastH3)", "manual": "You, with Gemini", "motion": "Moving pictures, no AI video", "kokoro": "Kokoro"}


def state():
    """What is there to work with."""
    s, on = settings(), comfy.status().get("running")
    it = services.comfy_installed()
    return {"ollama": bool(llm.ollama_models()) or bool(services.ollama_exe()) and s["director_ready"], "gemini": bool(s["gemini_key"]), "claude": bool(s["claude_key"]),
            "freevideo": bool(services.fv_installed() or freevideo.status().get("running")), "comfy": bool(it and services.klein_ready() or on), "vulkan": bool(services.vulkan_installed()),
            "ltx": bool(it and services.pack_ready("ltx")), "fasth3": bool(it and services.pack_ready("fasth3")), "manual": True, "motion": True, "kokoro": voice.ready()}


def _own(kind):
    s = settings()
    return s[f"comfy_{kind}_model"] == "custom" and bool(s[f"comfy_{kind}_workflow"])


def steps(p=None):
    """Every step with the engine that would do it now. p = the film to follow."""
    from .jobs import image_engine, video_engine
    s, have, o = settings(), state(), p["options"] if p else None
    try:
        clips, why = video_engine(o), ""
    except StudioError:
        clips, why = "", "No video engine is installed yet."
    pics = image_engine(o)

    def pick(key, rows):
        return {"key": key, "value": s[key], "rows": [["auto", "Choose for me", True], *([k, NAMES[k], have[k]] for k in rows)] if key != "director" else [[k, NAMES[k], have[k]] for k in rows]}
    out = [
        {"id": "story", "name": "Story", "by": "You", "ok": True, "go": "find"},
        {"id": "director", "name": "Script", "by": NAMES[s["director"]], "ok": have[s["director"]], "part": "ollama" if s["director"] == "ollama" else "",
         "why": "" if have[s["director"]] else "The AI director isn't installed yet." if s["director"] == "ollama" else f"Add your {NAMES[s['director']]} key in Settings.", "pick": pick("director", ("ollama", "gemini", "claude"))},
        {"id": "pictures", "name": "Pictures", "by": NAMES[pics] + (", your workflow" if pics == "comfy" and _own("image") else ""), "ok": have[pics], "part": pics if pics in ("comfy", "vulkan", "freevideo") else "",
         "why": "" if have[pics] else f"{NAMES[pics]} isn't ready. Install it in Setup, or choose another.", "pick": pick("image_engine", ("freevideo", "comfy", "vulkan", "gemini", "manual"))},
        {"id": "voices", "name": "Voices", "by": NAMES["kokoro"], "ok": have["kokoro"], "part": "kokoro", "why": "" if have["kokoro"] else "The voices aren't installed yet. They're small and quick to get.", "go": "voices"},
        {"id": "clips", "name": "Clips", "by": NAMES.get(clips, "Nobody yet") + (", your workflow" if clips == "comfy" and _own("video") else ""), "ok": bool(clips) and have[clips], "part": clips if clips in ("ltx", "fasth3", "vulkan", "freevideo", "comfy") else "",
         "why": why or ("" if have[clips] else f"{NAMES[clips]} isn't ready. Install it in Setup, or choose another."), "pick": pick("video_engine", ("ltx", "freevideo", "fasth3", "vulkan", "comfy", "motion"))},
        {"id": "film", "name": "Film", "by": "ffmpeg, built in", "ok": True},
        {"id": "watch", "name": "Watch and share", "by": "Here or on your phone", "ok": True, "go": "phone"}]
    if p:
        rows = [x for _, x in store.shots(p)]
        follow = store.followers(p)
        need = [x for x in rows if (x["id"] not in follow and o["drawn_by"] != "none") or x["image"]]
        done = {"story": (1, 1), "director": (sum(bool(x["shots"]) for x in p["scenes"]), max(1, len(p["scenes"]))), "pictures": (sum(bool(x["image"]) for x in need), len(need)),
                "clips": (sum(bool(x["clip"]) for x in rows if x["animate"]), sum(bool(x["animate"]) for x in rows)), "film": (len(p["films"][:1]), 1)}
        for r in out:
            if r["id"] in done:
                r["done"], r["of"] = done[r["id"]]
    return out


def check():
    """Try every connection for real, without starting long work. {step: "" or what is wrong}"""
    s, have, bad = settings(), state(), {}

    def test(name, f):
        try:
            bad[name] = f() or ""
        except (StudioError, OSError, ValueError) as e:
            bad[name] = str(e)
    rows = {r["id"]: r for r in steps()}
    for k, r in rows.items():
        bad[k] = "" if r["ok"] else r["why"]
    if s["director"] == "ollama" and have["ollama"]:
        def director():
            services.ensure("ollama")
            return "" if llm.ollama_models() else "Ollama runs, but has no writing model. Install the AI director in Setup."
        test("director", director)
    if have["vulkan"] and "vulkan" in (rows["pictures"]["part"], rows["clips"]["part"]):
        def card():
            vulkan._card()
        for k in ("pictures", "clips"):
            if rows[k]["part"] == "vulkan":
                test(k, card)
    if comfy.status().get("running"):
        if rows["pictures"]["part"] == "comfy":
            test("pictures", lambda: comfy.missing(comfy.sample("image")))
        if rows["clips"]["part"] in ("ltx", "fasth3", "comfy"):
            test("clips", lambda: comfy.missing(comfy.sample(rows["clips"]["part"] if rows["clips"]["part"] != "comfy" else "video")))
    test("film", lambda: "" if media.tool("ffmpeg") and media.tool("ffprobe") else "ffmpeg is missing. Install the app again.")
    return bad


def connect():
    """Put choices that can't work back to automatic. Returns (what was changed, what can be installed, what needs the user)."""
    s, have, fixed = settings(), state(), []
    for key, name in (("image_engine", "Pictures"), ("video_engine", "Clips")):
        if s[key] != "auto" and not have.get(s[key], False):
            save_settings({key: "auto"})
            fixed.append(f"{name}: the chosen engine isn't here, so the app chooses now.")
    if s["director"] != "ollama" and not have[s["director"]]:
        save_settings({"director": "ollama"})
        fixed.append("Script: there is no key, so this computer writes now.")
    for kind in ("image", "video"):
        if s[f"comfy_{kind}_model"] == "custom" and not s[f"comfy_{kind}_workflow"]:
            save_settings({f"comfy_{kind}_model": "klein" if kind == "image" else "h3"})
            fixed.append("ComfyUI: the missing workflow file was replaced by the built-in one.")
    ok = s["h3_license_ok"]
    v = services.components()
    parts = services.auto_parts(ok)
    asks = [c["name"] for c in v["components"] if c.get("pick") and not c["ready"] and c.get("license") and not ok]
    return fixed, parts, asks


# ---- the user's own ComfyUI workflows ---------------------------------------------------------------------------

def _up(g, start):
    """The parts that feed one part, nearest first."""
    seen, line = [], [start]
    while line:
        n = line.pop(0)
        if n in seen or n not in g:
            continue
        seen.append(n)
        line += [str(v[0]) for v in g[n]["inputs"].values() if isinstance(v, list) and len(v) == 2 and str(v[0]) in g]
    return seen


def wire(g, video):
    """Connect a workflow to this app: find where the prompt, picture, size and seed go and mark the places. Returns (workflow, what was found)."""
    if not isinstance(g, dict) or not g or not all(isinstance(n, dict) and "class_type" in n and isinstance(n.get("inputs"), dict) for n in g.values()):
        raise StudioError("This file can't be used. In ComfyUI open the menu, choose Workflow, then Export (API), and bring that file.")
    if "%PROMPT%" in json.dumps(g):
        return g, ["Your own marks are kept"]
    g, found = copy.deepcopy(g), []

    def words(n):
        return next((k for k in ("text", "prompt", "positive_prompt", "string", "value") if isinstance(g[n]["inputs"].get(k), str)), "")
    spots = []
    for n, x in g.items():
        for k in ("positive", "conditioning", "guider"):
            v = x["inputs"].get(k)
            if isinstance(v, list) and str(v[0]) in g:
                spots += [m for m in _up(g, str(v[0])) if words(m) and not (g[m]["class_type"].endswith(("Loader", "LoaderSimple", "Switch")))]
        if spots:
            break
    spots = spots or [n for n in g if words(n) in ("text", "prompt", "positive_prompt")]
    if not spots:
        raise StudioError("No place for the prompt was found in this workflow. Write %PROMPT% in its text box in ComfyUI and export it again.")
    # several texts can lead to one sampler; the one feeding "positive" comes first
    g[spots[0]]["inputs"][words(spots[0])] = "%PROMPT%"
    found.append("prompt")
    loaders = [n for n, x in g.items() if x["class_type"].startswith("LoadImage") and isinstance(x["inputs"].get("image"), str)]
    if video and not loaders:
        raise StudioError("This video workflow has no Load Image part. The app makes clips from pictures, so it needs one.")
    if video:
        g[loaders[0]]["inputs"]["image"] = "%IMAGE%"
        found.append("picture")
    size = seed = False
    for x in g.values():
        i, kind = x["inputs"], x["class_type"]
        if isinstance(i.get("width"), int) and isinstance(i.get("height"), int) and re.search(r"Empty|Latent|ToVideo|Scheduler", kind) and "Upscale" not in kind:
            i["width"], i["height"], size = "%WIDTH%", "%HEIGHT%", True
            if video and isinstance(i.get("length"), int):
                i["length"] = "%FRAMES%"
        for k in ("seed", "noise_seed"):
            if isinstance(i.get(k), int):
                i[k], seed = "%SEED%", True
    found += ["size"] * size + ["a new seed each time"] * seed
    if not any(re.search(r"Save(Image|Video|WEBM|Animated)|VideoCombine", x["class_type"]) for x in g.values()):
        raise StudioError("This workflow saves nothing. Add a Save Image or Save Video part and export it again.")
    return g, found


def add(kind, data):
    if kind not in ("image", "video"):
        raise StudioError("Choose pictures or clips.")
    try:
        g = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        raise StudioError("This isn't a workflow file. It should end in .json.") from None
    if isinstance(g, dict) and isinstance(g.get("prompt"), dict) and "class_type" not in g:
        g = g["prompt"]
    g, found = wire(g, kind == "video")
    f = data_dir() / "workflows" / f"{kind}.json"
    write_json(f, g)
    save_settings({f"comfy_{kind}_workflow": str(f), f"comfy_{kind}_model": "custom", f"{kind}_engine": "comfy"})
    return found


def drop(kind):
    if kind not in ("image", "video"):
        raise StudioError("Choose pictures or clips.")
    save_settings({f"comfy_{kind}_workflow": "", f"comfy_{kind}_model": "klein" if kind == "image" else "h3", f"{kind}_engine": "auto"})
