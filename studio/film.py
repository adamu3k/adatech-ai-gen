"""Turns the finished shots into one film, plus subtitles and a cut per part."""
import shutil
import tempfile
import time
from pathlib import Path

from . import director, media, slides, store, voice
from .config import Cancelled, StudioError, slug


def narration_file(p, sid):
    return store.folder(p["id"]) / "audio" / f"{sid}-narration.wav"


def line_file(p, sid, i):
    return store.folder(p["id"]) / "audio" / f"{sid}-line{i}.wav"


def _stale(out, key):
    note = out.with_suffix(".txt")
    return not out.is_file() or not note.is_file() or note.read_text(encoding="utf-8") != key


def speak(p, shot, cancelled=lambda: False):
    """Make the spoken files this shot needs; unchanged lines are kept. Returns [(wav, start, seconds, text)]."""
    o, at, out = p["options"], 0.3, []
    todo = []
    if shot["narration"]:
        todo.append((narration_file(p, shot["id"]), shot["narration"], o["narrator_voice"]))
    if o["sound"] == "kokoro" or (o["sound"] == "model" and shot["lines"] and (shot.get("clip_kind") == "motion" or shot.get("mute"))):
        vid = {c["id"]: c["voice_id"] for c in p["characters"]}
        todo += [(line_file(p, shot["id"], i), x["text"], vid.get(x["speaker"], "")) for i, x in enumerate(shot["lines"])]
    for f, text, v in todo:
        key = f"{v}|{text}"
        if _stale(f, key):
            voice.say(text, f, v)
            f.with_suffix(".txt").write_text(key, encoding="utf-8")
        secs = media.probe(f)["seconds"]
        out.append((f, at, secs, text))
        at += secs + 0.25
    return out


def parts_of(p):
    """Long films are cut into parts of about ten scenes."""
    n = len(p["scenes"])
    k = max(1, round(n / 10)) if n > 12 else 1
    size = -(-n // k)
    return [p["scenes"][i:i + size] for i in range(0, n, size)]


def build(p, ctx, part=0):
    pid, o = p["id"], p["options"]
    root = store.ensure_dirs(pid)
    w, h = store.export_size(o)
    parts = parts_of(p)
    if part and part > len(parts):
        raise StudioError("There is no such part.")
    scenes = parts[part - 1] if part else p["scenes"]
    todo = [(sc, s) for sc in scenes for s in sc["shots"] if s["image"] or s["clip"] or s.get("slide")]
    if not todo:
        raise StudioError("Make some pictures or clips first.")
    music = None
    if o["music"]:
        music = store.media(pid, o["music"])
    skipped = sum(len(sc["shots"]) for sc in scenes) - len(todo)
    title, deck = p["title"] or "My movie", slides.is_deck(p)
    with tempfile.TemporaryDirectory(prefix="aims-film-", ignore_cleanup_errors=True) as tmp:
        tmp, files, cues, at, stills = Path(tmp), [], [], 0.0, 0
        if o["title_card"]:
            files.append(media.card(tmp / "title.mov", title, f"Part {part}" if part else "", w, h))
            at = media.probe(files[0])["seconds"]
        for i, (scene, s) in enumerate(todo):
            if ctx.cancelled():
                raise Cancelled()
            ctx.progress(0.93 * i / len(todo), f"Preparing {'slide' if deck else 'shot'} {i + 1} of {len(todo)}")
            clip, own_sound = None, False
            if s["clip"]:
                clip = store.media(pid, s["clip"])
                own_sound = s["clip_kind"] == "ai" and o["sound"] == "model" and not s.get("mute")
            spoken = speak({**p, "options": o}, s if clip else {**s, "clip_kind": "motion"}, ctx.cancelled)
            if clip and s["clip_kind"] == "ai":
                secs = media.probe(clip)["seconds"]
            else:
                secs = s["seconds"]
            if spoken:
                secs = max(secs, spoken[-1][1] + spoken[-1][2] + 0.4)
            if s.get("slide"):
                secs = max(4.0, spoken[-1][1] + spoken[-1][2] + 0.7) if spoken else slides.seconds(s["narration"])
                clip = slides.render(o, s, store.media(pid, s["image"]) if s["image"] else None, clip if s["clip_kind"] == "ai" else None, tmp / f"slide{i}.mp4", secs, spoken[-1][2] if spoken else 0,
                                     w, h, i, len(todo), p["logline"], cancelled=ctx.cancelled)
            elif not clip or s["clip_kind"] == "motion":
                stills += 1
                move = director.MOVE.get(s["camera"], "push_in")
                clip = media.still_clip(store.media(pid, s["image"]) if s["image"] else clip, tmp / f"still{i}.mp4", secs, w, h, move, ctx.cancelled)
            mine = [x for _, a, d, t in spoken for x in slides.captions(t, a, d)] if deck else [(a, a + d, t) for _, a, d, t in spoken]
            if own_sound and s["lines"]:        # the model spoke these: share the shot out by length of line
                total = sum(director.words(x["text"]) or 1 for x in s["lines"])
                t = 0.3
                for x in s["lines"]:
                    d = (secs - 0.6) * (director.words(x["text"]) or 1) / total
                    mine.append((t, t + d - 0.05, x["text"]))
                    t += d
            mine.sort()
            first, last = (i == 0, i == len(todo) - 1) if deck else (s is scene["shots"][0], s is scene["shots"][-1])
            files.append(media.shot_part(clip, tmp / f"p{i:04d}.mov", w, h, secs, [(f, a) for f, a, _, _ in spoken], own_sound,
                                         0.35 if first else 0, 0.35 if last else 0, mine if o["subtitles"] else (), ctx.cancelled))
            cues += [(at + a, at + b, t) for a, b, t in mine]
            at += media.probe(files[-1])["seconds"]
        name = f"{slug(title)}{f'-part{part}' if part else ''}-{time.strftime('%Y%m%d-%H%M%S')}"
        out = root / "film" / f"{name}.mp4"
        ctx.progress(0.93, "Joining the film")
        total = media.join(files, out, tmp, music, o["music_volume"],
                           lambda f: ctx.progress(0.93 + 0.07 * f, "Joining the film"), ctx.cancelled)
        if cues:
            out.with_suffix(".srt").write_text(media.srt(cues), encoding="utf-8")
    if shutil.disk_usage(root).free < 2**30:
        ctx.progress(1, "Less than 1 GB of disk space left")
    return {"file": f"film/{out.name}", "srt": f"film/{out.stem}.srt" if cues else "", "seconds": round(total, 1), "part": part,
            "made": time.time(), "shots": len(todo), "stills": stills, "skipped": skipped}
