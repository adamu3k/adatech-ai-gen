"""The director's brain: a local model (Ollama), Gemini or Claude. All return one JSON object."""
import json
import re
import urllib.error
import urllib.request

from . import config
from .config import Cancelled, HttpError, StudioError, Unreachable, http, settings

NAMES = {"ollama": "Ollama (on this computer)", "gemini": "Google Gemini", "claude": "Claude"}


def parse_json(text):
    """The JSON object in a model's answer, even with a code fence or chatter around it."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start = text.find("{")
    while start >= 0:
        try:
            value, _ = json.JSONDecoder(strict=False).raw_decode(text[start:])
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
        start = text.find("{", start + 1)
    raise StudioError("The answer wasn't complete JSON.")


def ollama_models():
    try:
        rows = http(settings()["ollama_url"].rstrip("/") + "/api/tags", timeout=4).get("models", [])
    except StudioError:
        return None
    return [r["name"] for r in rows if "embed" not in r["name"]]


PREFER = ("qwen4", "qwen3.5:9b", "gemma4:12b", "qwen3:8b", "gemma4", "qwen3.5", "qwen3", "gemma3", "llama")


def pick_model(models):
    want = settings()["ollama_model"]
    if want:
        if want in models or want + ":latest" in models:
            return want
        raise StudioError(f"The model {want} isn't installed in Ollama. Get it in Settings, or choose another.")
    if not models:
        raise StudioError("The AI director has no model yet. Open Setup and install it.")
    small = [m for m in models if not re.search(r":(1[4-9]|[2-9]\d|\d{3,})b", m)] or models
    return next((m for want in PREFER for m in small if m.startswith(want)), small[0])


def _ollama(system, user, schema, on_text, cancelled):
    models = ollama_models()
    if models is None:
        raise StudioError("The AI director isn't running. Open Setup and install it, "
                          "or choose Gemini or Claude as the director in Settings.")
    body = {"model": pick_model(models), "stream": True, "think": False, "format": schema, "keep_alive": "5m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"num_ctx": 12288, "temperature": 0.7, "num_predict": 7000}}
    req = urllib.request.Request(settings()["ollama_url"].rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    text, last = "", {}
    try:
        with config._opener.open(req, timeout=600) as r:
            for line in r:
                if cancelled():
                    raise Cancelled()
                last = json.loads(line)
                if last.get("error"):
                    raise StudioError("Ollama: " + str(last["error"]))
                text += last.get("message", {}).get("content", "")
                on_text(len(text))
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from None
    except OSError as e:
        raise Unreachable(f"Ollama stopped answering: {e}") from None
    if last.get("done_reason") == "length":
        raise StudioError("The answer was cut off because it got too long.")
    return text


def _gemini(system, user, schema, on_text, cancelled):
    s = settings()
    if not s["gemini_key"]:
        raise StudioError("Add your Gemini key in Settings first (free at aistudio.google.com).")
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    r = http(f"https://generativelanguage.googleapis.com/v1beta/models/{s['gemini_text_model']}:generateContent",
             body, {"x-goog-api-key": s["gemini_key"]}, timeout=300)
    cand = (r.get("candidates") or [{}])[0]
    text = "".join(x.get("text", "") for x in cand.get("content", {}).get("parts", []) if not x.get("thought"))
    if not text:
        raise StudioError(f"Gemini gave no answer ({cand.get('finishReason') or r.get('promptFeedback') or 'unknown reason'}).")
    return text


def _claude(system, user, schema, on_text, cancelled):
    s = settings()
    if not s["claude_key"]:
        raise StudioError("Add your Claude key in Settings first.")
    r = http("https://api.anthropic.com/v1/messages",
             {"model": s["claude_model"], "max_tokens": 20000, "system": system, "messages": [{"role": "user", "content": user}]},
             {"x-api-key": s["claude_key"], "anthropic-version": "2023-06-01"}, timeout=600)
    if r.get("stop_reason") in ("max_tokens", "refusal"):
        raise StudioError("Claude stopped early: " + r["stop_reason"])
    return "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")


def ask(system, user, schema, check, on_text=lambda n: None, cancelled=lambda: False):
    """Ask until check(answer) accepts it (three tries), telling the model what was wrong each time."""
    call = {"ollama": _ollama, "gemini": _gemini, "claude": _claude}[settings()["director"]]
    system = system + "\nAnswer with one JSON object only, matching this JSON Schema:\n" + json.dumps(schema)
    note = ""
    for attempt in range(3):
        if cancelled():
            raise Cancelled()
        try:
            return check(parse_json(call(system, user + note, schema, on_text, cancelled)))
        except (HttpError, Unreachable):
            raise
        except (StudioError, KeyError, TypeError, ValueError, AttributeError) as e:
            if attempt == 2 or "Settings" in str(e) or "isn't running" in str(e):
                raise StudioError(f"The AI director couldn't finish this part. {e}") from None
            note = f"\n\nYour last answer could not be used: {e} Answer again, complete and valid."


def pull(model, ctx):
    """Download a model into Ollama. It carries on where it stopped."""
    req = urllib.request.Request(settings()["ollama_url"].rstrip("/") + "/api/pull", data=json.dumps({"model": model}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with config._opener.open(req, timeout=300) as r:
            for line in r:
                if ctx.cancelled():
                    raise Cancelled()
                v = json.loads(line)
                if v.get("error"):
                    raise StudioError("Ollama: " + v["error"])
                t, done = v.get("total") or 0, v.get("completed", 0)
                ctx.progress(done / t if t else None, f"Downloading the director {model}" + (f": {done / 2**30:.1f} of {t / 2**30:.1f} GB" if t else ""))
    except OSError as e:
        raise Unreachable(f"The director's download stopped ({e}). Try again to continue.") from None


def drop(model):
    """Remove one model from Ollama."""
    http(settings()["ollama_url"].rstrip("/") + "/api/delete", {"model": model}, method="DELETE", timeout=60)


def release():
    """Give the graphics card back before pictures and video start."""
    try:
        for m in http(settings()["ollama_url"].rstrip("/") + "/api/ps", timeout=4).get("models", []):
            http(settings()["ollama_url"].rstrip("/") + "/api/generate", {"model": m["name"], "keep_alive": 0}, timeout=20)
    except StudioError:
        pass
