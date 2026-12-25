"""The Models page: every model the app can use, for what, whether it suits this computer, and how to get it by hand."""
import shutil
from pathlib import Path

from . import hardware, llm, models, services, voice
from .config import StudioError, fat32, save_settings, settings
from .engines import vulkan

JOBS = {"write": "Write the script", "draw": "Draw the pictures", "move": "Make the clips", "speak": "Speak"}
WRITERS = [("qwen3.5:2b", 2.7, 0, "Small and quick. For computers without a strong card."), ("qwen3.5:4b", 3.3, 3.7, "Good stories on 4 to 6 GB cards."),
           ("qwen3.5:9b", 6.6, 7.4, "The best stories an 8 GB card can write."), ("gemma4:12b", 8.0, 11, "Rich language. For cards with 12 GB or more.")]
# id: (job, name, what it is good at, needs GB on the card, part it comes with, engine)
ROWS = {
    "klein": ("draw", "FLUX.2 Klein", "Keeps the same face in every picture. The best choice for movies.", 3.7, "vulkan", "Vulkan engine"),
    "klein8": ("draw", "FLUX.2 Klein, finer", "The same model with less squeezed out of it: cleaner faces, hands and small things.", 5.7, "", "Vulkan engine"),
    "zimage": ("draw", "Z-Image Turbo", "The most lifelike pictures. It can't keep one face the same, so it's best for presentations.", 5.7, "", "Vulkan engine"),
    "qwenimage": ("draw", "Qwen-Image", "Very good pictures that follow the prompt closely. Comes with the video engine.", 7.4, "freevideo", "FreeVideo"),
    "kleincomfy": ("draw", "FLUX.2 Klein for ComfyUI", "The same faces in every picture, on newer cards. Also runs your own workflows.", 7.4, "comfy", "ComfyUI"),
    "hand": ("draw", "Gemini, by hand", "Free, nothing to install. The app writes the prompts; you paste them in Gemini and bring the pictures back.", 0, "", ""),
    "fastwan": ("move", "FastWan 2.2", "Quick clips on almost any card, from 4 GB. The voices are added afterwards.", 3.7, "vulkan", "Vulkan engine"),
    "ltx": ("move", "LTX-2.5", "The fastest clips with speech, so lips match. Needs a free Hugging Face key.", 7.4, "ltx", "ComfyUI"),
    "fasth3": ("move", "FastH3", "Clips with speech for AMD, Tesla and older cards with 8 GB.", 7.4, "fasth3", "ComfyUI"),
    "h3": ("move", "MiniMax H3", "The best looking clips with speech, and the slowest. Comes with Qwen-Image.", 7.4, "freevideo", "FreeVideo"),
    "still": ("move", "Moving pictures", "No AI video: the camera glides over each picture. Free, quick, works on every computer.", 0, "", ""),
    "kokoro": ("speak", "Kokoro", "18 voices for the narrator and the characters. Works without a graphics card.", 0, "kokoro", "")}
USE = {"klein": {"image_engine": "vulkan", "vulkan_image_model": "klein"}, "klein8": {"image_engine": "vulkan", "vulkan_image_model": "klein8"}, "zimage": {"image_engine": "vulkan", "vulkan_image_model": "zimage"},
       "qwenimage": {"image_engine": "freevideo"}, "kleincomfy": {"image_engine": "comfy", "comfy_image_model": "klein"}, "hand": {"image_engine": "manual"},
       "fastwan": {"video_engine": "vulkan"}, "ltx": {"video_engine": "ltx"}, "fasth3": {"video_engine": "fasth3"}, "h3": {"video_engine": "freevideo"}, "still": {"video_engine": "motion"}}
AUTO = {"write": {"director": "ollama", "ollama_model": ""}, "draw": {"image_engine": "auto", "vulkan_image_model": "auto"}, "move": {"video_engine": "auto"}}
GB = {k: sum(gb for *_, gb in rows) for k, rows in models.EXTRA.items()}


def view():
    from .jobs import image_engine, video_engine
    setup = services.components()
    hw, parts, s = setup["hardware"], {c["id"]: c for c in setup["components"]}, settings()
    vram = (hw["gpu"]["vram_mb"] / 1024) if hw["gpu"] else 0
    tags = llm.ollama_models() or []
    out = []

    def writer():
        try:
            return llm.pick_model(tags) if tags and s["director"] == "ollama" else ""
        except StudioError:
            return ""
    now = writer()
    known = [w[0] for w in WRITERS]
    for tag, gb, need, good in WRITERS + [(t, 0, 0, "Already on this computer.") for t in tags if t not in known]:
        have = tag in tags
        out.append({"id": "write:" + tag, "job": "write", "name": tag.replace(":", " "), "good": good, "gb": gb, "engine": "Ollama", "ready": have, "using": tag == now, "best": tag == hw["director_model"],
                    "why": "", "slow": "" if have or vram >= need else f"Works, but slowly here: it's made for cards with {int(need) + 1} GB or more.", "part": "ollama", "own": have})
    pics, picmodel = image_engine(), vulkan.picture_model()
    try:
        clips = video_engine()
    except StudioError:
        clips = ""
    using = {{"vulkan": picmodel, "freevideo": "qwenimage", "comfy": "kleincomfy", "manual": "hand"}.get(pics), {"vulkan": "fastwan", "ltx": "ltx", "fasth3": "fasth3", "freevideo": "h3", "motion": "still"}.get(clips), "kokoro"}
    level = hw["level"]
    best = {"kokoro", {"full": "qwenimage", "comfy": "kleincomfy", "vulkan": "klein8" if vram >= 5.7 else "klein"}.get(level, "hand"),
            {"full": "ltx" if s["hf_key"] else "h3", "comfy": "ltx" if s["hf_key"] else "fasth3", "vulkan": "fastwan"}.get(level, "still")}
    for k, (job, name, good, need, part, engine) in ROWS.items():
        c = parts.get(part)
        r = {"id": k, "job": job, "name": name, "good": good, "engine": engine, "part": part, "using": k in using, "best": k in best, "slow": "", "why": ""}
        if c:
            r.update(gb=c["download_gb"], ready=c["ready"], why="" if c["ready"] else c["why"], license=bool(c.get("license")) and not s["h3_license_ok"], key=bool(c.get("key")) and not s["hf_key"], own=c["own"])
        elif k in models.EXTRA:
            base = parts["vulkan"]
            r.update(gb=round(GB[k] + (0 if base["ready"] else base["download_gb"]), 1), ready=vulkan.has(k), own=vulkan.has(k), why="" if base["ready"] else base["why"])
            if not r["why"] and vram < need:
                r["why"] = f"Needs a card with {'6' if need > 5 else '4'} GB or more."
            if not r["why"] and not r["ready"] and k == "klein8" and fat32(services.engines_dir()):
                r["why"] = services.FAT32.format(services.engines_dir().drive)
        else:
            r.update(gb=0, ready=True, own=False)
        r["using"] = r["using"] and r["ready"]
        out.append(r)
    auto = {"write": not s["ollama_model"] and s["director"] == "ollama", "draw": s["image_engine"] == "auto" and s["vulkan_image_model"] == "auto", "move": s["video_engine"] == "auto"}
    return {"models": out, "jobs": JOBS, "auto": auto, "director": s["director"]}


def use(mid):
    """Choose one by hand. 'auto:draw' lets the app choose again."""
    if mid.startswith("auto:"):
        return save_settings(AUTO[mid[5:]])
    if mid.startswith("write:"):
        if mid[6:] not in (llm.ollama_models() or []):
            raise StudioError("Install this model first.")
        return save_settings({"director": "ollama", "ollama_model": mid[6:]})
    row = next((r for r in view()["models"] if r["id"] == mid), None)
    if not row or mid not in USE:
        raise StudioError("Unknown model.")
    if not row["ready"]:
        raise StudioError("Install this model first.")
    return save_settings(USE[mid])


def _writer_disk(gb):
    """Ollama keeps its models in its own place, which may be on another disk than the engines."""
    home = Path(services.ollama_models_dir())
    while not home.exists():
        home = home.parent
    if shutil.disk_usage(home).free < (gb + 2) * 2**30:
        raise StudioError(f"The disk {home.drive or home} has too little room for this model: it needs {gb + 2:.0f} GB free. Make room there, or choose a smaller one.")


def install(mid, ctx):
    """The parts that aren't one of Setup's: a chosen writer, or an extra picture model."""
    if mid.startswith("write:"):
        tag = mid[6:]
        row = next((w for w in WRITERS if w[0] == tag), None)
        if not row:
            raise StudioError("Unknown model.")
        services.install_ollama(ctx, tag, lambda: _writer_disk(row[1]))
        return save_settings({"director": "ollama", "ollama_model": tag})
    if mid not in models.EXTRA:
        raise StudioError("Unknown model.")
    services.install_vulkan(ctx)
    services._need(GB[mid] + 1, "This model")
    done = 0
    for name, url, sha, gb in models.EXTRA[mid]:
        models.fetch(url, vulkan.model(name), lambda f, t, d=done, g=gb: ctx.progress((d + f * g) / GB[mid], t), ctx.cancelled, sha256=sha)
        done += gb
    return None


def remove(mid):
    if mid.startswith("write:"):
        llm.drop(mid[6:])
        if settings()["ollama_model"] == mid[6:]:
            save_settings({"ollama_model": ""})
        return
    if mid not in models.EXTRA:
        raise StudioError("Remove this one in Setup: it comes together with other models.")
    for name, *_ in models.EXTRA[mid]:
        vulkan.model(name).unlink(missing_ok=True)
    if settings()["vulkan_image_model"] == mid:
        save_settings({"vulkan_image_model": "auto"})


def by_hand(mid):
    """For slow internet or a computer without it: which files, from where, into which folder."""
    d = services.engines_dir()
    if mid.startswith("write:"):
        return {"folder": "", "files": [], "steps": ["Install Ollama from ollama.com on this computer.", f"Open Command Prompt (or a terminal) and type: ollama pull {mid[6:]}", "Come back here and press Look again."]}
    if mid in models.EXTRA or ROWS.get(mid, [""] * 5)[4] == "vulkan":
        rows = [(n, u) for n, u, *_ in (models.EXTRA.get(mid) or models.VULKAN)]
        first = "" if vulkan.exe().is_file() else "Install the Vulkan engine here first. It is small; stop the download when it starts on the first model."
        return {"folder": str(d / "Vulkan" / "models"), "files": [{"name": n, "url": u, "to": ""} for n, u in rows], "steps": [x for x in (first, "Download these files with any browser, or copy them from another computer.", "Put them in this folder, with exactly these names.", "Press Look again.") if x]}
    pack = {"ltx": "ltx", "fasth3": "fasth3", "kleincomfy": "klein"}.get(mid)
    if pack:
        where = services.comfy_root()
        return {"folder": str((Path(where) / "models") if where else d / "ComfyUI"), "files": [{"name": Path(n).name, "url": u, "to": str(Path(n).parent)} for n, u, _ in models.PACKS[pack][2]],
                "steps": ["Install ComfyUI here first, or show the app your own under Settings.", "Download these files. LTX-2.5 needs you to be signed in to Hugging Face and to have accepted its terms." if pack == "ltx" else "Download these files.", "Put each one in the folder named behind it, inside the models folder.", "Press Look again."]}
    if mid == "kokoro":
        return {"folder": str(voice.folder()), "files": [{"name": n, "url": voice.URL.format(n), "to": ""} for n in voice.FILES], "steps": ["Download these two files.", "Put them in this folder.", "Press Look again."]}
    return {"folder": "", "files": [], "steps": ["This one sets itself up while it installs, so it can't be brought in by hand. Press Install; a stopped download carries on where it was."]}


def level():
    return hardware.report()["level"]
