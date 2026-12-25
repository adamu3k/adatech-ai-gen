"""Model downloads that survive a bad connection: they continue where they stopped."""
import hashlib
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import Cancelled, StudioError, fat32, settings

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
# Video that comes with speech and sound, in the format ComfyUI streams best from memory to a small card
LTX_PAGE = HF + "Lightricks/LTX-2.5"
_L = LTX_PAGE + "/resolve/69ecadd4932572caf956135d41cbcdbd697aa442/"
LTX = [
    ("diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors", _L + "diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors", "c4279eeff115cbeaca494bd2183e7d768c38fe85a184dc6afbb7159157c44334"),
    ("text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors", _L + "text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors", "6ce688a0aa98a5fa36a9f1e6c3f42152a498cc2b53ee8c15674c64244f91487f"),
    ("vae/ltx-2.5-video-vae-conv-bf16.safetensors", _L + "vae/ltx-2.5-video-vae-conv-bf16.safetensors", "685b06ee3d9b2039647698fc4ea33175112462fc374e2777312c907897dfce8d"),
    ("vae/ltx-2.5-audio-vae-bf16.safetensors", _L + "vae/ltx-2.5-audio-vae-bf16.safetensors", "c52733d37f6a7fb7949c3dc0fb468c6cb2169e4d836983a73babb9f0d54837a5"),
    ("latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors", _L + "latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors", "eb5a71fe4068ee87ccdb1c3aa635e547ca76bd2d30ae20ae889f2c325c0677e8")]
_F = HF + "FastVideo/FastVideo-FastH3-Trim-Comfy/resolve/e7a92a67f10554631b7405e66a77c8d9df55cc2f/"
FASTH3 = [
    ("diffusion_models/fastvideo_fasth3_trim_8step_int8_convrot.safetensors", _F + "diffusion_models/fastvideo_fasth3_trim_8step_int8_convrot.safetensors", "ff6e40bc592f7362ea0d7bfcf4e0402bb2c26376d9d1bd4fffb047a5203c2153"),
    ("text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", _F + "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6"),
    ("vae/minimax_h3_video_vae_int8_convrot.safetensors", _F + "vae/minimax_h3_video_vae_int8_convrot.safetensors", "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
    ("vae/minimax_h3_audio_vae_fp32.safetensors", _F + "vae/minimax_h3_audio_vae_fp32.safetensors", "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48")]
# For the Vulkan engine: what an RX 5700 or BC-250 can hold
VULKAN = [
    ("flux-2-klein-4b-Q4_0.gguf", HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd/flux-2-klein-4b-Q4_0.gguf", "d1023499ef3f2f82ff7c50e6778495195c1b6cc34835741778868428111f9ff4"),
    ("Qwen3-4B-Q4_K_M.gguf", HF + "unsloth/Qwen3-4B-GGUF/resolve/22c9fc8a8c7700b76a1789366280a6a5a1ad1120/Qwen3-4B-Q4_K_M.gguf", "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a"),
    ("flux2-vae.safetensors", HF + "Comfy-Org/flux2-dev/resolve/9630c1b4b6e690497ae0c19bb6b1b35d4ebedcb7/split_files/vae/flux2-vae.safetensors", "d64f3a68e1cc4f9f4e29b6e0da38a0204fe9a49f2d4053f0ec1fa1ca02f9c4b5"),
    ("FastWan2.2-TI2V-5B-q6_k.gguf", HF + "Green-Sky/FastWan2.2-TI2V-5B-FullAttn-GGUF/resolve/3e8fe5537b1200654868aa24ea8d0f4012fb3a1e/FastWan2.2-TI2V-5B-q6_k.gguf", "416a87e30f2328dbefd7666ac90b395ead74f443748ff31c83483ac4ac6121cc"),
    ("umt5-xxl-encoder-Q4_K_M.gguf", HF + "city96/umt5-xxl-encoder-gguf/resolve/b535255bee98c2b0a59ea7c0ae2dcd0c6657b3b7/umt5-xxl-encoder-Q4_K_M.gguf", "17cf97a5bbbc60a646d6105b832b6f657ce904a8a1ad970e4b59df0c67584a40"),
    ("taew2_2.safetensors", HF + "Kijai/WanVideo_comfy/resolve/8260d429d19fd7a72304cad059160b95d843913f/taew2_2.safetensors", "885f67667e7d8838340d0c9ce03dd3f2da73bc2b44e3eda6e41ec1d0f725f97e")]
_Z = HF + "leejet/Z-Image-Turbo-GGUF/resolve/c61c0e422dc8b541b7548cf33a4ef8302b0f8085/"
# More picture models for the Vulkan engine, one by one: (file, address, SHA-256, GB)
EXTRA = {
    "klein8": [("flux-2-klein-4b-Q8_0.gguf", HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd/flux-2-klein-4b-Q8_0.gguf", "0bba6951258ec8f92d51114a8fa13e66828297bfff58a738f52729b3ef66fa28", 4.0)],
    "zimage": [("z_image_turbo-Q4_K.gguf", _Z + "z_image_turbo-Q4_K.gguf", "14b375ab4f226bc5378f68f37e899ef3c2242b8541e61e2bc1aff40976086fbd", 3.6),
               ("ae.safetensors", HF + "Comfy-Org/z_image_turbo/resolve/6fc90a3b1b653e935a0d175e260736de25b84df5/split_files/vae/ae.safetensors", "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38", 0.3)]}
SPEED = {"rate": 0.0, "at": 0.0}        # how fast this connection has been lately, in bytes a second
PACKS = {"ltx": ("LTX-2.5: fast video with speech and sound", 39.7, LTX),
         "fasth3": ("FastH3 Trim: a lighter MiniMax H3", 38.0, FASTH3),
         "klein": ("FLUX.2 Klein 4B: pictures, keeps faces the same", 12.5, KLEIN),
         "zimage": ("Z-Image Turbo: very realistic pictures, no face references", 14.6, ZIMAGE),
         "h3": ("MiniMax H3: video with speech and sound", 41.0, H3)}


def left_words(s):
    return "less than a minute left" if s < 60 else f"about {round(s / 60)} min left" if s < 5400 else f"about {s / 3600:.1f} hours left"


def fetch(url, target, progress=lambda f, t: None, cancelled=lambda: False, name=None, sha256=None, key=""):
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
        if key:                     # unredirected: the key goes to Hugging Face only, never on to its file servers
            req.add_unredirected_header("Authorization", "Bearer " + key)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                if total >= 2**32 - 1 and fat32(target.parent):
                    raise StudioError(f"{name} is {total / 2**30:.1f} GB, and disk {target.absolute().drive} is formatted as FAT32, which can't hold files over 4 GB. Choose a disk formatted as NTFS or exFAT.")
                if total and shutil.disk_usage(target.parent).free < total - have + 2**30:
                    raise StudioError(f"Not enough disk space for {name} ({total / 2**30:.1f} GB).")
                began, start = time.time(), have
                with part.open("ab" if have else "wb") as f:
                    while chunk := r.read(1 << 20):
                        if cancelled():
                            raise Cancelled()
                        f.write(chunk)
                        have += len(chunk)
                        failures = 0
                        spent = time.time() - began
                        text = ""
                        if spent > 3:
                            rate = (have - start) / spent
                            if spent > 12:              # follow changes in the connection
                                began, start = began + spent / 2, start + (have - start) / 2
                            SPEED.update(rate=rate, at=time.time())
                            text = f", {rate / 2**20:.1f} MB/s, {left_words((total - have) / rate)}" if total and rate else ""
                        progress(have / total if total else 0, f"Downloading {name}: {have / 2**30:.2f} of {total / 2**30:.2f} GB{text}")
            if total and have < total:
                raise OSError("connection closed early")
            break
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:              # the part file was already complete
                break
            if e.code in (401, 403) and url.startswith(LTX_PAGE):
                raise StudioError("Hugging Face didn't allow the LTX-2.5 download. Sign in there, accept the terms on the LTX-2.5 page, "
                                  "then check the key you saved in Setup.") from None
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
    for i, (rel, url, sha) in enumerate(files):
        fetch(url, root / rel, lambda f, t, i=i: progress((i + f) / len(files), t), cancelled,
              sha256=sha if isinstance(sha, str) else None, key=settings()["hf_key"] if key == "ltx" else "")
