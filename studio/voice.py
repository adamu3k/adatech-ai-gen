"""Kokoro TTS (Kokoro-82M, Apache-2.0) on the processor, so it can work while the graphics card makes video."""
import json
import threading
import time
import uuid
import wave

from .config import StudioError, data_dir, write_json

URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/{}"
FILES = {"kokoro-v1.0.int8.onnx": 88_000_000, "voices-v1.0.bin": 26_000_000}
VOICES = {
    "bm_george": ("George, British man, narrator", "male"), "bm_fable": ("Fable, British man, storyteller", "male"),
    "bm_lewis": ("Lewis, British man, deep", "male"), "bm_daniel": ("Daniel, British man, calm", "male"),
    "am_michael": ("Michael, American man, warm", "male"), "am_fenrir": ("Fenrir, American man, strong", "male"),
    "am_onyx": ("Onyx, American man, deep", "male"), "am_echo": ("Echo, American man, clear", "male"),
    "am_puck": ("Puck, American man, young", "male"),
    "bf_emma": ("Emma, British woman, clear", "female"), "bf_isabella": ("Isabella, British woman, soft", "female"),
    "bf_alice": ("Alice, British woman, older", "female"), "bf_lily": ("Lily, British woman, young", "female"),
    "af_heart": ("Heart, American woman, warm", "female"), "af_bella": ("Bella, American woman, bright", "female"),
    "af_nicole": ("Nicole, American woman, whispery", "female"), "af_sarah": ("Sarah, American woman, calm", "female"),
    "af_kore": ("Kore, American woman, firm", "female"),
}
_lock = threading.Lock()
_shelf = threading.Lock()
MOST = 4000                 # letters in one go: about five minutes of speech
_engine = None


def folder():
    return data_dir() / "models" / "kokoro"


def ready():
    return all((folder() / n).is_file() and (folder() / n).stat().st_size > s for n, s in FILES.items())


def download(progress=lambda f, t: None, cancelled=lambda: False):
    from .models import fetch
    for name in FILES:
        fetch(URL.format(name), folder() / name, progress, cancelled, f"Kokoro voice ({name})")


def speeches():
    try:
        rows = json.loads((data_dir() / "speech" / "list.json").read_text(encoding="utf-8"))
        return [r for r in rows if (data_dir() / "speech" / r["file"]).is_file()]
    except (OSError, ValueError):
        return []


def speech(text, voice, speed):
    """Read a text aloud and keep the recording in the Voices page."""
    text = (text or "").strip()
    if len(text) > MOST:
        raise StudioError(f"That's {len(text)} letters. Read it in pieces of at most {MOST}.")
    row = {"id": uuid.uuid4().hex[:10], "text": text[:300], "voice": voice if voice in VOICES else "bm_george", "made": time.time()}
    row["file"] = row["id"] + ".wav"
    row["seconds"] = round(say(text, data_dir() / "speech" / row["file"], row["voice"], min(1.6, max(0.6, float(speed or 1)))), 1)
    with _shelf:
        write_json(data_dir() / "speech" / "list.json", [row, *speeches()][:100])
    return row


def forget(sid):
    with _shelf:
        rows = speeches()
        for r in rows:
            if r["id"] == sid:
                (data_dir() / "speech" / r["file"]).unlink(missing_ok=True)
        write_json(data_dir() / "speech" / "list.json", [r for r in rows if r["id"] != sid])


def cast(characters):
    """Give everyone a different voice that suits them; keep the ones already chosen."""
    used = [c["voice_id"] for c in characters if c.get("voice_id")]
    for c in characters:
        if not c.get("voice_id"):
            pool = [v for v, (_, g) in VOICES.items() if g == c.get("gender", "male")] or list(VOICES)
            c["voice_id"] = next((v for v in pool if v not in used), pool[len(used) % len(pool)])
            used.append(c["voice_id"])


def say(text, out, voice="bm_george", speed=1.0):
    """Writes a WAV and returns its length in seconds."""
    global _engine
    text = " ".join((text or "").split())
    if not text:
        raise StudioError("There is nothing to read.")
    voice = voice if voice in VOICES else "bm_george"
    with _lock:
        if _engine is None:
            if not ready():
                download()
            try:
                from kokoro_onnx import Kokoro
            except ImportError as e:
                raise StudioError(f"The Kokoro voice engine isn't installed: {e}") from None
            _engine = Kokoro(str(folder() / "kokoro-v1.0.int8.onnx"), str(folder() / "voices-v1.0.bin"))
        samples, rate = _engine.create(text, voice=voice, speed=float(speed), lang="en-gb" if voice[0] == "b" else "en-us")
    import numpy as np
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return len(pcm) / rate
