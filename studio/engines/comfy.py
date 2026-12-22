"""ComfyUI: builds the official Klein / Z-Image / MiniMax H3 graphs, or runs a workflow the user exported."""
import json
import os
import time
import urllib.parse
import uuid
from pathlib import Path

from ..config import Cancelled, HttpError, StudioError, Unreachable, http, save_settings, settings

CLIENT = uuid.uuid4().hex


def base():
    return settings()["comfy_url"].rstrip("/")


def status():
    for url in dict.fromkeys([base(), "http://127.0.0.1:8188", "http://127.0.0.1:8000"]):
        try:
            s = http(url + "/system_stats", timeout=4)
        except StudioError:
            continue
        if "system" in s:
            if url != base():
                save_settings({"comfy_url": url})
            return {"running": True, "version": s["system"].get("comfyui_version", ""), "url": url}
    return {"running": False}


def upload(path):
    path = Path(path)
    b = "aims" + os.urandom(12).hex()
    name = f"aims_{uuid.uuid4().hex[:12]}{path.suffix.lower()}"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode() + path.read_bytes() + f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{b}--\r\n".encode()
    r = http(base() + "/upload/image", body, {"Content-Type": "multipart/form-data; boundary=" + b}, timeout=300)
    return (r["subfolder"] + "/" if r.get("subfolder") else "") + r["name"]


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def klein(prompt, refs, w, h, seed):
    """FLUX.2 Klein 4B distilled, 4 steps; each reference picture is chained in, so faces carry over."""
    g = {"unet": node("UNETLoader", unet_name="flux-2-klein-4b-fp8.safetensors", weight_dtype="default"),
         "clip": node("CLIPLoader", clip_name="qwen_3_4b.safetensors", type="flux2", device="default"),
         "vae": node("VAELoader", vae_name="flux2-vae.safetensors"),
         "pos": node("CLIPTextEncode", clip=["clip", 0], text=prompt),
         "neg": node("ConditioningZeroOut", conditioning=["pos", 0])}
    pos, neg = ["pos", 0], ["neg", 0]
    for i, name in enumerate(refs):
        g[f"img{i}"] = node("LoadImage", image=name)
        g[f"fit{i}"] = node("ImageScaleToTotalPixels", image=[f"img{i}", 0], upscale_method="lanczos", megapixels=1.0, resolution_steps=1)
        g[f"enc{i}"] = node("VAEEncode", pixels=[f"fit{i}", 0], vae=["vae", 0])
        g[f"p{i}"] = node("ReferenceLatent", conditioning=pos, latent=[f"enc{i}", 0])
        g[f"n{i}"] = node("ReferenceLatent", conditioning=neg, latent=[f"enc{i}", 0])
        pos, neg = [f"p{i}", 0], [f"n{i}", 0]
    g.update({"noise": node("RandomNoise", noise_seed=seed), "samp": node("KSamplerSelect", sampler_name="euler"),
              "sig": node("Flux2Scheduler", steps=4, width=w, height=h),
              "lat": node("EmptyFlux2LatentImage", width=w, height=h, batch_size=1),
              "guide": node("CFGGuider", model=["unet", 0], positive=pos, negative=neg, cfg=1),
              "run": node("SamplerCustomAdvanced", noise=["noise", 0], guider=["guide", 0], sampler=["samp", 0], sigmas=["sig", 0], latent_image=["lat", 0]),
              "dec": node("VAEDecode", samples=["run", 0], vae=["vae", 0]),
              "save": node("SaveImage", images=["dec", 0], filename_prefix="AdatechAIGen/picture")})
    return g


def zimage(prompt, w, h, seed):
    return {"unet": node("UNETLoader", unet_name="z_image_turbo_int8_convrot.safetensors", weight_dtype="default"),
            "clip": node("CLIPLoader", clip_name="qwen_3_4b.safetensors", type="lumina2", device="default"),
            "vae": node("VAELoader", vae_name="ae.safetensors"),
            "pos": node("CLIPTextEncode", clip=["clip", 0], text=prompt),
            "neg": node("ConditioningZeroOut", conditioning=["pos", 0]),
            "lat": node("EmptySD3LatentImage", width=w, height=h, batch_size=1),
            "shift": node("ModelSamplingAuraFlow", model=["unet", 0], shift=3),
            "run": node("KSampler", model=["shift", 0], positive=["pos", 0], negative=["neg", 0], latent_image=["lat", 0],
                        seed=seed, steps=8, cfg=1, sampler_name="res_multistep", scheduler="simple", denoise=1),
            "dec": node("VAEDecode", samples=["run", 0], vae=["vae", 0]),
            "save": node("SaveImage", images=["dec", 0], filename_prefix="AdatechAIGen/picture")}


def frames(seconds):
    """H3 makes 17n+5 frames at 24 a second."""
    n = max(5, round(seconds * 24))
    return n + (5 - n % 17) % 17


def h3(prompt, picture, w, h, seconds, seed):
    """MiniMax H3 picture-to-video with sound, 8-step turbo, decoded in tiles so 8 GB is enough."""
    return {"unet": node("UNETLoader", unet_name="minimax_h3_fl2va_pruned_int8_convrot.safetensors", weight_dtype="default"),
            "lora": node("LoraLoaderModelOnly", model=["unet", 0], lora_name="minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", strength_model=1.0),
            "clip": node("CLIPLoader", clip_name="qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", type="minimax", device="default"),
            "vae": node("VAELoader", vae_name="minimax_h3_video_vae_int8_convrot.safetensors"),
            "avae": node("VAELoader", vae_name="minimax_h3_audio_vae_fp32.safetensors"),
            "img": node("LoadImage", image=picture),
            "cond": node("MiniMaxH3ImageToVideo", clip=["clip", 0], vae=["vae", 0], prompt=prompt, width=w, height=h,
                         length=frames(seconds), first_frame=["img", 0]),
            "noise": node("RandomNoise", noise_seed=seed), "samp": node("KSamplerSelect", sampler_name="res_multistep"),
            "sig": node("BasicScheduler", model=["lora", 0], scheduler="simple", steps=8, denoise=1.0),
            "guide": node("BasicGuider", model=["lora", 0], conditioning=["cond", 0]),
            "run": node("SamplerCustomAdvanced", noise=["noise", 0], guider=["guide", 0], sampler=["samp", 0], sigmas=["sig", 0], latent_image=["cond", 1]),
            "dec": node("VAEDecodeTiled", samples=["run", 0], vae=["vae", 0], tile_size=512, overlap=64, temporal_size=24, temporal_overlap=4),
            "adec": node("VAEDecodeAudio", samples=["run", 0], vae=["avae", 0]),
            "vid": node("CreateVideo", images=["dec", 0], audio=["adec", 0], fps=24.0, bit_depth=8),
            "save": node("SaveVideo", video=["vid", 0], filename_prefix="AdatechAIGen/clip", format="mp4", codec="auto")}


def custom(path, values):
    """A workflow exported with "Export (API)": %PROMPT%, %IMAGE%, %WIDTH%, %HEIGHT%, %SECONDS%, %FRAMES%, %SEED% are filled in."""
    try:
        g = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StudioError(f"Your ComfyUI workflow can't be read: {e}") from None
    if not isinstance(g, dict) or not g or not all(isinstance(n, dict) and "class_type" in n for n in g.values()):
        raise StudioError("That workflow isn't in API format. In ComfyUI choose Export (API).")

    def fill(v):
        if isinstance(v, dict):
            return {k: fill(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fill(x) for x in v]
        if isinstance(v, str):
            if v.strip("%") in values and v == f"%{v.strip('%')}%":
                return values[v.strip("%")]
            for k, x in values.items():
                v = v.replace(f"%{k}%", str(x))
        return v
    if "%PROMPT%" not in json.dumps(g):
        raise StudioError("Put %PROMPT% in your workflow's text box so the app knows where the prompt goes.")
    return fill(g)


def missing(graph):
    """What this ComfyUI lacks, in words, before a long job fails halfway."""
    for kind in dict.fromkeys(n["class_type"] for n in graph.values()):
        info = http(f"{base()}/object_info/{urllib.parse.quote(kind)}", timeout=60).get(kind)
        if not info:
            return f"This ComfyUI doesn't know the node {kind}. Update ComfyUI."
        need = {**info.get("input", {}).get("required", {}), **info.get("input", {}).get("optional", {})}
        for n in graph.values():
            if n["class_type"] != kind:
                continue
            for key, value in n["inputs"].items():
                if not (isinstance(value, str) and value.endswith(".safetensors")) or key not in need:
                    continue
                spec = need[key]
                opts = spec[0] if isinstance(spec[0], list) else (spec[1].get("options") if len(spec) > 1 and isinstance(spec[1], dict) else None)
                if isinstance(opts, list) and value not in opts:
                    return f"ComfyUI is missing the model {value}. Open Setup and install ComfyUI again; what is already there is kept."
    return ""


def _run(graph, ctx, kinds):
    pid = ctx.ext.get("comfy")
    if pid:
        try:
            q = http(base() + "/queue", timeout=20)
            alive = any(pid in row for row in q.get("queue_running", []) + q.get("queue_pending", []))
            if not alive and pid not in http(f"{base()}/history/{pid}", timeout=20):
                pid = None
        except HttpError:
            pid = None
    if not pid:
        graph = graph()
        problem = missing(graph)
        if problem:
            raise StudioError(problem)
        try:
            pid = http(base() + "/prompt", {"prompt": graph, "client_id": CLIENT}, timeout=60)["prompt_id"]
        except HttpError as e:
            errs = [f"{v.get('class_type')}: {x.get('message')} {x.get('details', '')}" for v in (e.data.get("node_errors") or {}).values() for x in v.get("errors", [])]
            raise StudioError("ComfyUI refused the job. " + ("; ".join(errs[:3]) or str(e))) from None
        ctx.remember(comfy=pid)
    began, lost = time.time(), 0
    while True:
        if ctx.cancelled():
            try:
                http(base() + "/queue", {"delete": [pid]}, timeout=10, raw=True)
                running = http(base() + "/queue", timeout=10).get("queue_running", [])
                if any(pid in row for row in running):          # never stop someone else's job
                    http(base() + "/interrupt", {"prompt_id": pid}, timeout=10, raw=True)
            except StudioError:
                pass
            raise Cancelled()
        try:
            h = http(f"{base()}/history/{pid}", timeout=30).get(pid)
            lost = 0
        except Unreachable:
            lost += 1
            if lost > 40:
                raise StudioError("ComfyUI stopped answering. Start it again, then click Retry.") from None
            time.sleep(3)
            continue
        if h:
            st = h.get("status", {})
            if st.get("status_str") == "error":
                m = next((d for k, d in st.get("messages", []) if k == "execution_error"), {})
                raise StudioError("ComfyUI: " + (m.get("exception_message") or "the job failed").strip()[:500])
            for out in h.get("outputs", {}).values():
                for rows in out.values():
                    for f in rows if isinstance(rows, list) else []:
                        if isinstance(f, dict) and str(f.get("filename", "")).lower().endswith(kinds):
                            return f
            raise StudioError("ComfyUI finished, but the workflow saved no file. Add a Save node.")
        ctx.progress(None, f"ComfyUI is working, {int(time.time() - began)} s")
        time.sleep(1.5)


def _save(f, out):
    q = urllib.parse.urlencode({k: f.get(k, "") for k in ("filename", "subfolder", "type")})
    Path(out).write_bytes(http(f"{base()}/view?{q}", timeout=900, raw=True))
    return out


def image(ctx, prompt, refs, w, h, seed, out):
    s = settings()

    def graph():
        if s["comfy_image_model"] == "custom":
            return custom(s["comfy_image_workflow"], {"PROMPT": prompt, "WIDTH": w, "HEIGHT": h, "SEED": seed,
                                                      **({"IMAGE": upload(refs[0])} if refs else {})})
        if s["comfy_image_model"] == "zimage":
            return zimage(prompt, w, h, seed)
        return klein(prompt, [upload(r) for r in refs[:4]], w, h, seed)
    return _save(_run(graph, ctx, (".png", ".jpg", ".jpeg", ".webp")), out)


def video(ctx, prompt, picture, w, h, seconds, seed, out, refs=(), voices=()):
    s = settings()

    def graph():
        name = upload(picture)
        if s["comfy_video_model"] == "custom":
            return custom(s["comfy_video_workflow"], {"PROMPT": prompt, "IMAGE": name, "WIDTH": w, "HEIGHT": h,
                                                      "SECONDS": seconds, "FRAMES": frames(seconds), "SEED": seed})
        return h3(prompt, name, w, h, seconds, seed)
    return _save(_run(graph, ctx, (".mp4", ".webm", ".mkv", ".mov")), out)


def release():
    try:
        http(base() + "/free", {"unload_models": True, "free_memory": True}, timeout=30, raw=True)
    except StudioError:
        pass
