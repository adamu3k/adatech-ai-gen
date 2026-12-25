"""stable-diffusion.cpp over Vulkan (Metal on a Mac): pictures and clips on cards that CUDA and ROCm leave out, such as the RX 5700 and BC-250.

One hidden program per job, so nothing stays on the card afterwards. Clips have no sound; Kokoro speaks the lines.
"""
import os
import re
import subprocess
import time
from pathlib import Path

from .. import hardware, media
from ..config import NO_WINDOW, PLATFORM, Cancelled, StudioError, run, settings

SIZE = {"draft": ((640, 384), (512, 512)), "balanced": ((832, 480), (640, 640)), "quality": ((1280, 704), (960, 960))}
FPS, MOST = 16, 121          # it is made for clips of at most 121 frames


def size(aspect, quality):
    wide, square = SIZE[quality]
    return square if aspect == "1:1" else wide[::-1] if aspect == "9:16" else wide


def picture_size(aspect, quality):
    """Pictures may be larger than the clips made from them: a third more in each direction costs little time and faces come out cleaner."""
    g = hardware.report()["gpu"]
    if quality != "balanced" or g and g["vram_mb"] < 5700:      # with faces to follow, a 4 GB card would need twice as long
        return size(aspect, "quality" if quality == "quality" else "balanced")
    return (768, 768) if aspect == "1:1" else (576, 1024) if aspect == "9:16" else (1024, 576)


def frames(seconds):
    """This model makes 4n+1 frames."""
    return min(MOST, -(-round(seconds * FPS) // 4) * 4 + 1)


def root():
    from .. import services
    return services.engines_dir() / "Vulkan"


def exe():
    return root() / "engine" / ("sd-cli.exe" if os.name == "nt" else "sd-cli")


def model(name):
    return root() / "models" / name


FILES = {"klein": "flux-2-klein-4b-Q4_0.gguf", "klein8": "flux-2-klein-4b-Q8_0.gguf", "zimage": "z_image_turbo-Q4_K.gguf"}


def has(name):
    return model(FILES[name]).is_file() and (name != "zimage" or model("ae.safetensors").is_file())


def picture_model(faces=True):
    """Which picture model works: the chosen one, else the finest that is here. Presentations have no faces to keep, so they get the most lifelike one."""
    want = settings()["vulkan_image_model"]
    if want in FILES and has(want):
        return want
    g = hardware.report()["gpu"]
    if not g or g["vram_mb"] < 5700:        # Z-Image took 6 minutes a picture on a 4 GB card; Klein Q8 is bigger than such a card
        return "klein"
    if not faces and has("zimage"):
        return "zimage"
    return "klein8" if has("klein8") else "klein"


def device(text, name):
    """The engine's own name for the chosen card, from its list: 'Vulkan1<tab>NVIDIA GeForce GTX 1050 Ti'."""
    rows = re.findall(r"^(Vulkan\d+)\s+(.+?)\s*$", text, re.M)

    def words(t):
        return set(re.findall(r"[a-z0-9]+", re.sub(r"\((r|tm)\)", "", t.lower()))) - {"amd", "nvidia", "intel", "radeon", "graphics", "geforce", "series"}
    want = words(name)
    if "bc" in want:                # Linux calls the BC-250 by its chip
        want |= {"gfx1013"}
    best = max(rows, key=lambda r: len(words(r[1]) & want), default=None)
    if not best:
        raise StudioError("No Vulkan graphics driver was found. Install the newest driver for your card, then restart the computer.")
    return best[0] if words(best[1]) & want or len(rows) == 1 else ""


def _libs():
    """Mac and Linux must be told that its libraries are next to it."""
    return {} if PLATFORM == "windows" else {"DYLD_LIBRARY_PATH" if PLATFORM == "mac" else "LD_LIBRARY_PATH": str(exe().parent)}


def _card():
    if PLATFORM == "mac":           # Metal has one device, and it is the default
        return ""
    g = hardware.report()["gpu"]
    out = run([exe(), "--list-devices"], text=True, timeout=60, cwd=exe().parent, env={**os.environ, **_libs()})
    return device(out.stdout + out.stderr, g["name"] if g else "")


STEP = re.compile(r"(\d+)/(\d+) - ")


def follow(text, steps):
    """(how far, words) from what the engine printed so far. Steps count for most of the work, decoding for the rest."""
    text = text.replace("\r", "\n")
    at = text.rfind("sampling")
    if at < 0:
        return None, "Loading the model"
    end = text.find("sample completed", at)
    if end > 0:                     # what is counted now are the pieces of the picture being decoded
        part = STEP.findall(text[end:])
        return 0.85 + (0.12 * int(part[-1][0]) / int(part[-1][1]) if part else 0), "Finishing the frames"
    done = [int(a) for a, b in STEP.findall(text[at:]) if int(b) == steps]
    return (0.1 + 0.75 * done[-1] / steps if done else None), f"Step {(done[-1] if done else 0) + 1 if not done or done[-1] < steps else steps} of {steps}"


class NoRoom(StudioError):
    """The card ran out of memory."""


def _run(args, out, ctx, steps, tile=(256, 256)):
    from .. import services
    log = services._fresh_log("vulkan")
    card = _card()
    cmd = [exe(), *args, "--cfg-scale", "1", *(["--backend", card] if card else []), "--offload-to-cpu", "--vae-tiling", "--vae-tile-size", "{}x{}".format(*tile), "-o", out]
    p = services._spawn(cmd, exe().parent, _libs(), log, stdin=-3)
    try:
        while p.poll() is None:
            if ctx.cancelled():
                raise Cancelled()
            try:
                ctx.progress(*follow(log.read_bytes().decode("utf-8", "replace"), steps))
            except OSError:
                pass
            time.sleep(1)
    finally:
        services._kill(p)
    if p.returncode or not Path(out).is_file():
        text = services.tail(log, 40)
        if re.search(r"memory|DeviceLost|allocat|vae decode compute failed", text, re.I):
            raise NoRoom("The graphics card ran out of memory. Close other programs, or choose Draft.")
        raise StudioError("The Vulkan engine stopped. " + services.tail(log, 2)[-400:])


def image(ctx, prompt, refs, w, h, seed, out, faces=True):
    tmp, name = Path(out).with_suffix(".vk.png"), picture_model(faces)
    z = name == "zimage"
    if not model(FILES[name]).is_file():
        raise StudioError("The picture model isn't on this computer. Install it in Models.")
    steps = 8 if z else 4
    args = ["--diffusion-model", model(FILES[name]), "--llm", model("Qwen3-4B-Q4_K_M.gguf"), "--vae", model("ae.safetensors" if z else "flux2-vae.safetensors"),
            "-p", prompt, "-W", w, "-H", h, "-s", seed, "--steps", steps, "--sampling-method", "euler", *(() if z else (x for r in refs[:3] for x in ("-r", r)))]
    try:
        try:                                # each tile gets colours of its own, so small tiles leave patches on faces
            _run(args, tmp, ctx, steps, (min(w, 512), min(h, 512)))
        except NoRoom:
            try:
                _run(args, tmp, ctx, steps)
            except NoRoom:                  # last try: a smaller picture
                small = picture_size("1:1" if w == h else "16:9" if w > h else "9:16", "draft")
                if small[0] >= w:
                    raise
                args[args.index("-W") + 1], args[args.index("-H") + 1] = small
                _run(args, tmp, ctx, steps)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def even_light(clip, picture, w, h, out):
    """The model makes frames darker and harsher than the picture it started from. Bring each one back, and add silent sound."""
    import numpy as np
    ff, raw = media.tool("ffmpeg"), ["-f", "rawvideo", "-pix_fmt", "yuv444p"]
    still = run([ff, "-v", "error", "-i", picture, "-vf", media.cover(w, h), "-frames:v", "1", *raw, "-"]).stdout
    want = np.frombuffer(still, np.uint8).reshape(3, -1).astype(np.float32)
    mean, spread = want.mean(1), want.std(1) + 1
    src = subprocess.Popen([ff, "-v", "error", "-i", str(clip), *raw, "-"], stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    dst = subprocess.Popen([ff, "-v", "error", "-y", *raw, "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a",
                            "-shortest", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], stdin=subprocess.PIPE, creationflags=NO_WINDOW)
    try:
        now = None
        while len(b := src.stdout.read(3 * w * h)) == 3 * w * h:
            f = np.frombuffer(b, np.uint8).reshape(3, -1).astype(np.float32)
            m, s = f.mean(1), f.std(1) + 1
            fix = np.stack([np.clip(spread / s, 0.7, 1.25), m, mean + 0.15 * (m - mean)])      # a little of the change may be real, such as a lamp going out
            now = fix if now is None else 0.7 * now + 0.3 * fix         # slowly, so nothing flickers
            gain, old, new = now
            dst.stdin.write(np.clip((f - old[:, None]) * gain[:, None] + new[:, None], 0, 255).astype(np.uint8).tobytes())
    finally:
        dst.stdin.close()
        src.stdout.close()
        src.wait()
        dst.wait()
    if dst.returncode or now is None:
        raise StudioError("The clip couldn't be saved.")


def video(ctx, prompt, picture, w, h, seconds, seed, out, **_):
    """FastWan 2.2 5B in three steps, decoded by the tiny decoder, which small cards can hold."""
    tmp = Path(out).with_suffix(".vk.avi")
    try:
        _run(["-M", "vid_gen", "--diffusion-model", model("FastWan2.2-TI2V-5B-q6_k.gguf"), "--t5xxl", model("umt5-xxl-encoder-Q4_K_M.gguf"),
              "--tae", model("taew2_2.safetensors"), "-i", picture, "-p", prompt, "-W", w, "-H", h, "--video-frames", frames(seconds), "--fps", FPS,
              "--sampling-method", "lcm", "--steps", 3, "--sigmas", "1,0.757,0.522,0", "-s", seed], tmp, ctx, 3)
        ctx.progress(0.97, "Saving the clip")
        even_light(tmp, picture, w, h, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out
