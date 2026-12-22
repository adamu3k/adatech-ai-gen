"""FreeVideo (Apache-2.0, FlashML): MiniMax H3 tuned for 8 GB cards. Driven through its local agent API."""
import os
import time
import urllib.parse
from pathlib import Path

from ..config import Cancelled, HttpError, StudioError, Unreachable, http, save_settings, settings

API = "/freevideo/agent/v1"
DONE = ("succeeded", "failed", "cancelled", "interrupted")
_token = {}


def base():
    return settings()["freevideo_url"].rstrip("/")


def connect(url=None):
    """FreeVideo tells programs on this computer where its access token is; the user types nothing."""
    url = url or base()
    if url in _token:
        return _token[url]
    guide = http(f"{url}{API}/connect?lang=en&format=json", timeout=6)
    try:
        token = Path(guide["token_file"]).read_text(encoding="ascii").strip()
    except (KeyError, OSError):
        raise StudioError("FreeVideo is running, but its access token can't be read. Restart FreeVideo.") from None
    _token[url] = token
    return token


def call(path, body=None, timeout=60, raw=False, method=None):
    for attempt in (0, 1):
        try:
            return http(base() + path, body, {"Authorization": "Bearer " + connect(), "X-FreeVideo-Client": "adatech-ai-gen"},
                        timeout=timeout, raw=raw, method=method)
        except HttpError as e:
            if e.status in (401, 403) and not attempt:      # reinstalled or token changed
                _token.clear()
                continue
            raise


def status():
    urls = dict.fromkeys([base(), "http://127.0.0.1:8188", "http://127.0.0.1:8189"])
    for url in urls:
        try:
            connect(url)
            if url != base():
                save_settings({"freevideo_url": url})
            info = call(API, timeout=10)
            return {"running": True, "version": str(info.get("version", "")), "url": url}
        except (Unreachable, HttpError):
            _token.pop(url, None)
        except StudioError as e:
            return {"running": False, "error": str(e)}
    return {"running": False}


def upload(path):
    path = Path(path)
    boundary = "aims" + os.urandom(12).hex()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"media{path.suffix.lower()}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    r = http(base() + API + "/media", body, {"Authorization": "Bearer " + connect(), "X-FreeVideo-Client": "adatech-ai-gen",
             "Content-Type": "multipart/form-data; boundary=" + boundary}, timeout=600)
    return r["file"]


def _run(spec, ctx):
    """Submit once, remember the job number, then follow it. After a restart it follows the same job again."""
    jid = ctx.ext.get("freevideo")
    if jid:
        try:
            if call(f"{API}/jobs/{jid}", timeout=20).get("status") not in (DONE[0], "waiting", "queued", "running"):
                jid = None
        except HttpError:
            jid = None
    if not jid:
        spec = spec() if callable(spec) else spec
        jid = call(f"{API}/jobs", spec, timeout=120)["job"]["id"]
        ctx.remember(freevideo=jid)
    lost = 0
    while True:
        if ctx.cancelled():
            try:
                call(f"{API}/jobs/{jid}/cancel", {}, timeout=20)
            except StudioError:
                pass
            raise Cancelled()
        try:
            job = call(f"{API}/jobs/{jid}?wait=5", timeout=60)
            lost = 0
        except Unreachable:
            lost += 1
            if lost > 24:
                raise Unreachable("The video engine stopped answering. Press Autopilot or Retry to start it again.") from None
            ctx.progress(None, "Waiting for FreeVideo to answer")
            time.sleep(5)
            continue
        state = job.get("status")
        if state == "succeeded":
            return job["result"]
        if state in DONE:
            e = job.get("error") or {}
            raise StudioError("FreeVideo: " + (" ".join(str(e.get(k)) for k in ("message", "next") if e.get(k)) or state))
        g = job.get("progress") or {}
        left = g.get("remaining_seconds")
        ctx.progress(g.get("fraction"), (g.get("phase") or state or "").replace("_", " ").capitalize()
                     + (f", about {max(1, round(left / 60))} min left" if isinstance(left, (int, float)) else ""))


def _save(url, out):
    # only the FreeVideo server we asked, never an address inside an answer
    path = urllib.parse.urlsplit(url)
    Path(out).write_bytes(call(path.path + ("?" + path.query if path.query else ""), timeout=900, raw=True))
    return out


def image(ctx, prompt, refs, w, h, seed, out):
    def spec():
        return {"kind": "image", "prompt": prompt, "width": w, "height": h, "seed": seed,
                **({"images": [upload(r) for r in refs[:4]]} if refs else {}), "label": ctx.label}
    return _save(_run(spec, ctx)["url"], out)


def video(ctx, prompt, picture, w, h, seconds, seed, out, refs=(), voices=()):
    def spec():
        if voices:
            media = {"references": [{"file": upload(picture)}, *({"file": upload(r)} for r in refs), *({"file": upload(v)} for v in voices)]}
        else:
            media = {"first": {"file": upload(picture)}}
        return {"prompt": prompt, "width": w, "height": h, "seconds": seconds, "seed": seed, "quality": "light",
                "media": media, "label": ctx.label}
    return _save(_run(spec, ctx)["video"]["url"], out)


def release():
    try:
        call(f"{API}/gpu/release", {}, timeout=60)
    except StudioError:
        pass
