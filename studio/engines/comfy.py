"""ComfyUI: builds the official Klein / Z-Image / MiniMax H3 graphs, or runs a workflow the user exported."""
import base64
import json
import os
import socket
import struct
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from .. import hardware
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


def fasth3(prompt, picture, w, h, seconds, seed, sparse=False):
    """FastH3 Trim: MiniMax H3 with fewer layers, made for 8 steps. Decoded in tiles so 8 GB is enough."""
    g = h3(prompt, picture, w, h, seconds, seed)
    g["unet"] = node("UNETLoader", unet_name="fastvideo_fasth3_trim_8step_int8_convrot.safetensors", weight_dtype="default")
    g["lora"] = node("MiniMaxH3SigmaShift", model=["unet", 0], shift_video=10.0, shift_audio=3.0)
    if sparse:              # the shortcut this model was trained with; its fast code is for RTX 30-series and newer
        g["shift"] = g["lora"]
        g["lora"] = node("BlockSparseAttention", model=["shift", 0], selection="vsa", start_percent=0.2, end_percent=1.0, dense_blocks="",
                         min_tokens=12288, extra_tokens=256, sink_conditioning="exact_kv_and_rows", verbose=False)
        g["lora"]["inputs"]["selection.keep_percent"] = 10.0
    return g


LTX_SIZE = {        # multiples of 64: the first pass works at half size, in steps of 32
    "draft": ((640, 384), (512, 512)), "balanced": ((896, 512), (704, 704)), "quality": ((1280, 704), (960, 960))}


def ltx_size(aspect, quality):
    wide, square = LTX_SIZE[quality]
    return square if aspect == "1:1" else wide[::-1] if aspect == "9:16" else wide


def ltx_frames(seconds):
    """LTX makes 8n+1 frames at 24 a second."""
    return -(-round(seconds * 24) // 8) * 8 + 1


def ltx(prompt, picture, w, h, seconds, seed):
    """LTX-2.5 distilled, as in its official ComfyUI workflow: 8 steps at half size, enlarged, then 3 steps; sound comes with it."""
    n = ltx_frames(seconds)

    def passes(name, latent, sigmas, seed):
        return {name + "noise": node("RandomNoise", noise_seed=seed), name + "samp": node("KSamplerSelect", sampler_name="euler_ancestral"),
                name + "sig": node("ManualSigmas", sigmas=sigmas),
                name + "guide": node("LTXVDualCFGGuider", model=["unet", 0], positive=["cond", 0], negative=["cond", 1], video_cfg=1.0, audio_cfg=1.0),
                name + "run": node("SamplerCustomAdvanced", noise=[name + "noise", 0], guider=[name + "guide", 0], sampler=[name + "samp", 0],
                                   sigmas=[name + "sig", 0], latent_image=latent),
                name + "split": node("LTXVSeparateAVLatent", av_latent=[name + "run", 0])}
    return {"unet": node("UNETLoader", unet_name="ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors", weight_dtype="default"),
            "clip": node("CLIPLoader", clip_name="gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors", type="ltxv", device="default"),
            "vae": node("VAELoader", vae_name="ltx-2.5-video-vae-conv-bf16.safetensors"),
            "avae": node("VAELoader", vae_name="ltx-2.5-audio-vae-bf16.safetensors"),
            "up": node("LatentUpscaleModelLoader", model_name="ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors"),
            "img": node("LoadImage", image=picture), "first": node("LTXVPreprocess", image=["img", 0], img_compression=18),
            "pos": node("CLIPTextEncode", clip=["clip", 0], text=prompt),
            "neg": node("CLIPTextEncode", clip=["clip", 0], text="subtitles, captions, on-screen text, watermark, video game, childish, ugly, distorted face"),
            "cond": node("LTXVConditioning", positive=["pos", 0], negative=["neg", 0], frame_rate=24.0),
            "empty": node("EmptyLTXVLatentVideo", width=w // 2, height=h // 2, length=n, batch_size=1),
            "start": node("LTXVImgToVideoInplace", vae=["vae", 0], image=["first", 0], latent=["empty", 0], strength=0.7, bypass=False),
            "quiet": node("LTXVEmptyLatentAudio", audio_vae=["avae", 0], frames_number=n, frame_rate=24, batch_size=1),
            "both": node("LTXVConcatAVLatent", video_latent=["start", 0], audio_latent=["quiet", 0]),
            **passes("a_", ["both", 0], "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0", seed),
            "big": node("LTXVLatentUpsampler", samples=["a_split", 0], upscale_model=["up", 0], vae=["vae", 0]),
            "again": node("LTXVImgToVideoInplace", vae=["vae", 0], image=["first", 0], latent=["big", 0], strength=1.0, bypass=False),
            "both2": node("LTXVConcatAVLatent", video_latent=["again", 0], audio_latent=["a_split", 1]),
            **passes("b_", ["both2", 0], "0.85, 0.7250, 0.4219, 0.0", seed + 1),
            "dec": node("VAEDecodeTiled", samples=["b_split", 0], vae=["vae", 0], tile_size=512, overlap=64, temporal_size=64, temporal_overlap=16),
            "adec": node("LTXVAudioVAEDecode", samples=["b_split", 1], audio_vae=["avae", 0]),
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


def sample(kind):
    """The workflow that would run, with stand-in values: to check it, or to save it as a file."""
    s, text = settings(), {"PROMPT": "%PROMPT%", "IMAGE": "%IMAGE%", "WIDTH": 640, "HEIGHT": 384, "SECONDS": 3, "FRAMES": 73, "SEED": 1}
    if kind in ("image", "video") and s[f"comfy_{kind}_model"] == "custom":
        return custom(s[f"comfy_{kind}_workflow"], text)
    if kind == "image":
        kind = s["comfy_image_model"]
    makers = {"klein": lambda: klein("%PROMPT%", [], 1344, 768, 1), "zimage": lambda: zimage("%PROMPT%", 1344, 768, 1), "ltx": lambda: ltx("%PROMPT%", "%IMAGE%", 896, 512, 4, 1),
              "fasth3": lambda: fasth3("%PROMPT%", "%IMAGE%", 832, 480, 4, 1), "h3": lambda: h3("%PROMPT%", "%IMAGE%", 832, 480, 4, 1)}
    kind = "h3" if kind == "video" else kind
    if kind not in makers:
        raise StudioError("Unknown workflow.")
    return makers[kind]()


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


# ---- progress: ComfyUI reports every step over a web socket --------------------------------------------------------

LIVE = {}               # job -> {"done": finished parts, "now": the part at work, "step": (n, of)}
_ear = None
WORK = {"SamplerCustomAdvanced": 60, "KSampler": 60, "KSamplerAdvanced": 60, "VAEDecodeTiled": 14, "VAEDecode": 6, "CLIPTextEncode": 5,
        "MiniMaxH3ImageToVideo": 8, "UNETLoader": 2, "CLIPLoader": 2, "LTXVAudioVAEDecode": 1, "SaveVideo": 2}
WORDS = {"CLIPTextEncode": "Reading the prompt", "MiniMaxH3ImageToVideo": "Reading the prompt", "VAEDecodeTiled": "Finishing the frames",
         "VAEDecode": "Finishing the picture", "SaveVideo": "Saving the clip", "CreateVideo": "Saving the clip"}


def heard(text):
    """Keep what one message says about a job."""
    try:
        m = json.loads(text)
        kind, d = m["type"], m["data"]
        if not isinstance(d, dict) or not d.get("prompt_id"):
            return
    except (ValueError, KeyError, TypeError):
        return
    v = LIVE.setdefault(d["prompt_id"], {"done": set(), "now": "", "step": None})
    while len(LIVE) > 20:
        LIVE.pop(next(iter(LIVE)))
    if kind == "executing" and d.get("node"):
        if v["now"] and v["now"] != d["node"]:
            v["done"].add(v["now"])
        v["now"], v["step"] = str(d["node"]), None
    elif kind == "execution_cached":
        v["done"].update(map(str, d.get("nodes") or []))
    elif kind == "executed" and d.get("node"):
        v["done"].add(str(d["node"]))
    elif kind == "progress" and d.get("max"):
        v["now"], v["step"] = str(d.get("node") or v["now"]), (d["value"], d["max"])
    elif kind == "progress_state":
        for n, x in (d.get("nodes") or {}).items():
            if x.get("state") == "finished":
                v["done"].add(str(n))
            elif x.get("state") == "running" and x.get("max", 0) > 1:
                v["now"], v["step"] = str(n), (x["value"], x["max"])


def far(graph, live):
    """(fraction, words) for a job, weighing each part by how long it usually takes."""
    weigh = {n: WORK.get(x["class_type"], 0.3) for n, x in graph.items()}
    done = sum(w for n, w in weigh.items() if n in live["done"])
    now, step = live["now"], live["step"]
    kind = graph.get(now, {}).get("class_type", "")
    if step and now not in live["done"]:
        done += weigh.get(now, 0) * step[0] / step[1]
    text = WORDS.get(kind, "")
    if kind.startswith(("Sampler", "KSampler")):
        text = f"Step {min(int(step[0]) + 1, int(step[1]))} of {int(step[1])}" if step else "Loading the model"
        rounds = [n for n, x in graph.items() if x["class_type"] == kind]
        if len(rounds) > 1 and now in rounds:
            text += f", round {rounds.index(now) + 1} of {len(rounds)}"
    return min(0.99, done / (sum(weigh.values()) or 1)), text or "Getting ready"


def _exactly(s, n):
    out = b""
    while len(out) < n:
        b = s.recv(n - len(out))
        if not b:
            raise OSError("closed")
        out += b
    return out


def _listen(url):
    global _ear
    try:
        at = urllib.parse.urlsplit(url)
        with socket.create_connection((at.hostname, at.port or 80), timeout=10) as s:
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall(f"GET /ws?clientId={CLIENT} HTTP/1.1\r\nHost: {at.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            head = b""
            while b"\r\n\r\n" not in head:
                head += _exactly(s, 1)
            if b" 101 " not in head.split(b"\r\n")[0]:
                return
            _ear["ready"].set()
            s.settimeout(None)
            parts = b""
            while True:
                a, b = _exactly(s, 2)
                n = b & 127
                n = struct.unpack(">H", _exactly(s, 2))[0] if n == 126 else struct.unpack(">Q", _exactly(s, 8))[0] if n == 127 else n
                data, op = _exactly(s, n), a & 15
                if op == 8:
                    return
                if op == 9:             # answer a ping, or it hangs up
                    mask = os.urandom(4)
                    s.sendall(bytes([0x8A, 0x80 | n]) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))
                elif op in (0, 1, 2):
                    parts = data if op else parts + data
                    if op:
                        text = op == 1
                    if a & 128 and text:
                        heard(parts.decode("utf-8", "replace"))
    except (OSError, ValueError):
        pass
    finally:
        _ear["ready"].set()
        _ear = None


def listen():
    """Start listening if nobody is. Without it films are still made; only the progress is a guess."""
    global _ear
    if _ear is None:
        _ear = {"ready": threading.Event()}
        threading.Thread(target=_listen, args=(base(),), name="comfy-progress", daemon=True).start()
        ear = _ear
        if ear:
            ear["ready"].wait(5)


def _run(graph, ctx, kinds):
    listen()
    parts = {}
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
        graph = parts = graph()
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
        listen()
        now = LIVE.get(pid)
        ctx.progress(*(far(parts, now) if now and parts else (None, f"Working, {int(time.time() - began)} s")))
        time.sleep(1)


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


def video(ctx, prompt, picture, w, h, seconds, seed, out, refs=(), voices=(), model=""):
    s = settings()

    def graph():
        name = upload(picture)
        if model == "ltx":
            return ltx(prompt, name, w, h, seconds, seed)
        if model == "fasth3":
            gpu = hardware.report()["gpu"]
            return fasth3(prompt, name, w, h, seconds, seed, bool(gpu) and gpu["compute"] >= 8)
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
