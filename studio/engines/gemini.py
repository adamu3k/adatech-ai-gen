"""Pictures through the Gemini API (paid per picture; the Gemini website is the free way)."""
import base64
from pathlib import Path

from ..config import StudioError, http, settings

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def image(ctx, prompt, refs, w, h, seed, out):
    s = settings()
    if not s["gemini_key"]:
        raise StudioError("Add your Gemini key in Settings, or use the Gemini tab to do it free by hand.")
    parts = [{"text": prompt}] + [{"inline_data": {"mime_type": MIME[Path(r).suffix.lower()],
                                                   "data": base64.b64encode(Path(r).read_bytes()).decode()}} for r in refs]
    ctx.progress(None, "Gemini is drawing")
    r = http(f"https://generativelanguage.googleapis.com/v1beta/models/{s['gemini_image_model']}:generateContent",
             {"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {
                 "aspectRatio": "16:9" if w > h else "9:16" if h > w else "1:1", "imageSize": "1K"}}},
             {"x-goog-api-key": s["gemini_key"]}, timeout=300)
    cand = (r.get("candidates") or [{}])[0]
    for p in cand.get("content", {}).get("parts", []):
        if not p.get("thought") and p.get("inlineData"):
            Path(out).write_bytes(base64.b64decode(p["inlineData"]["data"]))
            return out
    raise StudioError(f"Gemini didn't return a picture ({cand.get('finishReason') or 'no reason given'}). Change the prompt and try again.")
