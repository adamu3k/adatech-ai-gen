"""Kokoro TTS (Kokoro-82M, Apache-2.0) on the processor, so it can work while the graphics card makes video."""
import threading
import wave

from .config import StudioError, data_dir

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
_engine = None


def folder():
    return data_dir() / "models" / "kokoro"


def ready():
    return all((folder() / n).is_file() and (folder() / n).stat().st_size > s for n, s in FILES.items())


def download(progress=lambda f, t: None, cancelled=lambda: False):
    from .models import fetch
    for name in FILES:
        fetch(URL.format(name), folder() / name, progress, cancelled, f"Kokoro voice ({name})")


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
