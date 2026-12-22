"""Model downloads that survive a bad connection: they continue where they stopped."""
import hashlib
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import Cancelled, StudioError, settings

HF = "https://huggingface.co/"
KLEIN = [
    ("diffusion_models/flux-2-klein-4b-fp8.safetensors", HF + "black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/flux-2-klein-4b-fp8.safetensors", 4070624520),
    ("text_encoders/qwen_3_4b.safetensors", HF + "Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors", 8044982048),
    ("vae/flux2-vae.safetensors", HF + "Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors", 336213556)]
ZIMAGE = [
    ("diffusion_models/z_image_turbo_int8_convrot.safetensors", HF + "Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors", 6201001296),
    ("text_encoders/qwen_3_4b.safetensors", HF + "Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors", 8044982048),
    ("vae/ae.safetensors", HF + "Comfy-Org/z_image_turbo/resolve/main/split_files/vae/ae.safetensors", 335304388)]
H3 = [
    ("diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", HF + "Comfy-Org/MiniMax-H3/resolve/main/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", 0),
    ("text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", HF + "Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", 15687142551),
    ("vae/minimax_h3_video_vae_int8_convrot.safetensors", HF + "Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_video_vae_int8_convrot.safetensors", 2811065184),
    ("vae/minimax_h3_audio_vae_fp32.safetensors", HF + "Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors", 605254808),
    ("loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", HF + "lightx2v/Minimax-h3-Turbo/resolve/main/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", 0)]
PACKS = {"klein": ("FLUX.2 Klein 4B: pictures, keeps faces the same", 12.5, KLEIN),
         "zimage": ("Z-Image Turbo: very realistic pictures, no face references", 14.6, ZIMAGE),
         "h3": ("MiniMax H3: video with speech and sound", 41.0, H3)}


def fetch(url, target, progress=lambda f, t: None, cancelled=lambda: False, name=None, sha256=None):
    target = Path(target)
    name = name or target.name
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    failures = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "adatech-ai-gen", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                if total and shutil.disk_usage(target.parent).free < total - have + 2**30:
                    raise StudioError(f"Not enough disk space for {name} ({total / 2**30:.1f} GB).")
                with part.open("ab" if have else "wb") as f:
                    while chunk := r.read(1 << 20):
                        if cancelled():
                            raise Cancelled()
                        f.write(chunk)
                        have += len(chunk)
                        failures = 0
                        progress(have / total if total else 0, f"Downloading {name}: {have / 2**30:.2f} of {total / 2**30:.2f} GB")
            if total and have < total:
                raise OSError("connection closed early")
            break
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:              # the part file was already complete
                break
            raise StudioError(f"{name} can't be downloaded (HTTP {e.code}). {url}") from None
        except (OSError, urllib.error.URLError) as e:
            failures += 1
            if failures > 8:
                raise StudioError(f"The download of {name} keeps failing: {e}. Try again to continue where it stopped.") from None
            for _ in range(min(30, 2 ** failures)):
                if cancelled():
                    raise Cancelled() from None
                time.sleep(1)
    if sha256:
        h = hashlib.sha256()
        with part.open("rb") as f:
            while chunk := f.read(1 << 22):
                h.update(chunk)
        if h.hexdigest() != sha256:
            part.unlink()
            raise StudioError(f"{name} was damaged on the way and has been removed. Download it again.")
    part.replace(target)
    return target


def models_dir():
    d = settings()["comfy_dir"]
    if not d:
        raise StudioError("Tell the app where ComfyUI is first (Settings, ComfyUI folder).")
    d = Path(d)
    for c in (d / "models", d / "ComfyUI" / "models", d):
        if (c / "diffusion_models").is_dir() or (c / "checkpoints").is_dir():
            return c
    raise StudioError(f"There's no ComfyUI models folder in {d}.")


def pack_status():
    try:
        root = models_dir()
    except StudioError:
        root = None
    return [{"id": k, "name": n, "gb": gb, "ready": bool(root and all((root / f).is_file() for f, _, _ in files))}
            for k, (n, gb, files) in PACKS.items()]


def get_pack(key, progress, cancelled):
    root, files = models_dir(), PACKS[key][2]
    for i, (rel, url, _) in enumerate(files):
        fetch(url, root / rel, lambda f, t, i=i: progress((i + f) / len(files), t), cancelled)
