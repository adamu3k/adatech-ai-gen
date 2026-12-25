"""Presentations: a topic or notes -> slides with a spoken explanation, an animated video, and a PowerPoint file.

Slides travel through the same project as a movie: a section is a scene and a slide is a shot. So pictures, Gemini, voices and the queue work the same.
"""
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from . import llm, media, store
from .config import WEB, StudioError

LAYOUTS = {"cover": "Cover", "points": "Picture and points", "number": "Big number", "chart": "Bar chart", "picture": "Whole picture", "quote": "One strong sentence", "end": "Closing"}
#            background, text, softer text, accent
THEMES = {"night": ("Night", "0C0E15", "FFFFFF", "B4BAD0", "8B6CFF"), "light": ("Light", "F7F5F0", "1B1B22", "5C5C6B", "5B3DF0"),
          "forest": ("Forest", "0F241C", "F2FFF8", "A9CDBD", "2FD08F"), "sunset": ("Sunset", "2A1218", "FFF4EC", "DDB6A8", "FF8A4C"), "gold": ("Black and gold", "14110A", "FFF9EA", "CFC3A0", "F2B93B")}
STYLES = {"slidephoto": ("Photos", "Photorealistic high-quality photograph, natural light, true colours, sharp subject"),
          "slide3d": ("Soft 3D pictures", "Clean modern 3D illustration, soft rounded shapes, smooth matte materials, gentle studio light, simple background"),
          "slideflat": ("Flat drawings", "Clean flat vector illustration, simple bold shapes, few harmonious colours, plain background")}
SECONDS = 18                    # an ordinary slide
FADE = 0.25

T = {"type": "string"}


def _obj(**p):
    return {"type": "object", "properties": p, "required": list(p)}


def _arr(x):
    return {"type": "array", "items": x}


SLIDE = _obj(layout={"type": "string", "enum": list(LAYOUTS)}, heading=T, points=_arr(T), say=T, picture=T, number=T, bars=_arr(_obj(label=T, value={"type": "number"})))
PLAN = _obj(title=T, subtitle=T, sections=_arr(_obj(title=T, summary=T)))
SLIDES = _obj(slides=_arr(SLIDE))
FULL = _obj(title=T, subtitle=T, sections=_arr(_obj(title=T, summary=T, slides=_arr(SLIDE))))

RULES = """You are a warm, clear teacher who designs excellent presentations. You turn a topic or notes into slides that are read aloud by a narrator.
Rules:
- Teach one idea per slide, in a sensible order, in plain everyday words. Give examples from daily life.
- Be correct. Use only facts you are sure of or that are in the material. Never invent numbers, names, quotes or sources."""
SLIDE_RULES = """Slide rules:
- "heading": at most 7 words. "points": 2 to 4 short points of at most 9 words, no full stops. They summarise what is said; they don't repeat it word for word.
- "say": what the narrator says on this slide, 35 to 55 words of natural speech that explain the points in the same order.
- "picture": one concrete thing or scene to show, with the main subject in the middle. No text, charts, screens or logos in it.
- "layout": "points" for most slides. "number" when one number from the material matters; put it in "number", such as "3 in 10". "chart" only when the material gives numbers to compare; put them in "bars". "quote" for one strong sentence in "heading". "picture" for a scene that speaks for itself. "cover" only for the first slide of all, "end" only for the last.
- Leave "number" empty and "bars" empty when they aren't used."""


def is_deck(p):
    return p["options"].get("kind") == "slides"


def size(o):
    """(sections, slides in each)"""
    n = max(4, round(o["minutes"] * 60 / SECONDS))
    parts = max(1, round(n / 6))
    return parts, max(2, round(n / parts))


def _brief(p):
    o = p["options"]
    return (f"MATERIAL:\n{p['story']}\n\nLanguage of the slides and the narrator: {o['language']}. Descriptions of pictures: English."
            + (f"\nPresented by: {o['presenter']}." if o.get("presenter") else ""))


def _text(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def make_plan(v, most=0):
    """The AI's plan as project data. Small models plan more sections than asked, which would double the length: the extra ones join the last."""
    raw = [x for x in v.get("sections") or [] if isinstance(x, dict)]
    if most and len(raw) > most:
        rest = raw[most - 1:]
        v = {**v, "sections": raw[:most - 1] + [{"title": v.get("title") if most == 1 else rest[0].get("title"), "summary": " ".join(f"{_text(x.get('title'), 90)}: {_text(x.get('summary'), 300)}" for x in rest)}]}
    rows = [{"id": store.new_id(), "title": _text(x.get("title"), 90) or "Part", "location": "", "time": "day", "mood": "", "summary": _text(x.get("summary"), 700), "characters": [], "shots": []}
            for x in v.get("sections") or []]
    if not rows:
        raise StudioError("There were no sections.")
    place = {"id": store.new_id(), "name": "Slides", "description": "", "image": ""}
    for r in rows:
        r["location"] = place["id"]
    return {"title": _text(v.get("title"), 90), "logline": _text(v.get("subtitle"), 200), "characters": [], "locations": [place], "scenes": rows}


def clean(v):
    """One slide, with only what can be drawn."""
    bars = []
    for b in v.get("bars") or []:
        try:
            bars.append({"label": _text(b.get("label"), 40), "value": float(b.get("value"))})
        except (TypeError, ValueError, AttributeError):
            pass
    bars = [b for b in bars if b["label"] and b["value"] >= 0][:6]
    out = {"layout": v.get("layout") if v.get("layout") in LAYOUTS else "points", "heading": _text(v.get("heading"), 140),
           "points": [t for t in (_text(x, 160).lstrip("-•* ").rstrip(".") for x in v.get("points") or []) if t][:6], "number": _text(v.get("number"), 24), "bars": bars}
    if out["layout"] == "chart" and len(bars) < 2 or out["layout"] == "number" and not out["number"]:
        out["layout"] = "points"
    return out


def seconds(say):
    return max(4.0, round(len(re.findall(r"[\w'’-]+", say or "")) / 2.4 + 1.2, 1))


def new(p, v=None):
    from . import director
    v = v or {"layout": "points", "heading": "New slide", "points": []}
    s = director.new_shot({"narration": _text(v.get("say"), 1500), "picture": _text(v.get("picture"), 500), "camera": "slow push in",
                           "animate": bool(p["options"].get("moving")), "slide": clean(v)})
    s["seconds"] = seconds(s["narration"])
    return s


def make_slides(v, p, scene):
    rows = [new(p, x) for x in v.get("slides") or [] if _text(x.get("heading"), 9) and _text(x.get("say"), 9)]
    if len(rows) < 1:
        raise StudioError("There were no slides.")
    first, last = scene is p["scenes"][0], scene is p["scenes"][-1]
    for i, s in enumerate(rows):
        lay = s["slide"]["layout"]
        if first and i == 0:
            s["slide"].update(layout="cover", heading=p["title"] or s["slide"]["heading"])
        elif last and i == len(rows) - 1 and len(rows) > 1:
            s["slide"]["layout"] = "end"
        elif lay in ("cover", "end"):
            s["slide"]["layout"] = "points"
    for i, s in enumerate(rows):
        s["camera"] = ("slow push in", "slow pull out", "slow pan right", "slow pan left")[i % 4]
    return rows


def write_plan(p, on_text, cancelled):
    n, k = size(p["options"])
    ask = (_brief(p) + f"\n\nPlan a presentation of about {p['options']['minutes']:g} minutes in exactly {n} section{'s' if n > 1 else ''} of about {k} slides. "
           "Give the title (at most 8 words), a one-sentence subtitle, and the sections. No slides yet."
           + (" This one section must cover the whole topic: why it matters, the main answers or steps, and what to do." if n == 1 else " Together they must answer the whole topic, with most of the time for the answers or steps."))
    return llm.ask(RULES, ask, PLAN, lambda v: make_plan(v, n), on_text, cancelled)


def write_slides(p, scene, on_text, cancelled, note=""):
    _, k = size(p["options"])
    i, n = p["scenes"].index(scene), len(p["scenes"])
    ask = _brief(p) + f"\n\nPresentation: {p['title']}. {p['logline']}\nSECTIONS:\n" + "\n".join(f"{j + 1}. {s['title']}: {s['summary']}" for j, s in enumerate(p["scenes"]))
    ask += f"\n\nWrite section {i + 1} of {n}, \"{scene['title']}\", as {k} slides."
    ask += " Its first slide is the cover: greet the listener and say what they will learn." if i == 0 else " Go straight on from the section before, without a new greeting."
    ask += " Its last slide is the closing: sum up in one or two sentences and say what to do next." if i == n - 1 else ""
    ask += " It is the only section, so it must give the full answer to the topic: spend one slide on why, and the others on what to do, one step or tip each." if n == 1 else ""
    if len(re.findall(r"\d+", p["story"])) >= 3 and i == 0:
        ask += " The material gives numbers. Show the ones that can be compared on one slide with the layout \"chart\": copy them exactly into \"bars\"."
    if note:
        ask += f"\nFollow this wish closely: {note}"
    return llm.ask(RULES + "\n" + SLIDE_RULES, ask, SLIDES, lambda v: make_slides(v, p, scene), on_text, cancelled)


def handoff(p):
    import json
    n, k = size(p["options"])
    return (f"{RULES}\n{SLIDE_RULES}\n\n{_brief(p)}\n\nWrite the whole presentation: {n} sections of about {k} slides each, about {p['options']['minutes']:g} minutes in all. "
            f"The first slide is the cover, the last one the closing.\nAnswer with one JSON object only, in a code block, matching this JSON Schema:\n{json.dumps(FULL)}")


def apply_full(p, v):
    plan = make_plan(v)
    q = {**p, **plan}
    if p.get("user_title"):
        q["title"] = p["title"]
    for scene, raw in zip(plan["scenes"], v["sections"]):
        try:
            scene["shots"] = make_slides(raw, q, scene)
        except StudioError:
            pass
    return plan


def picture_prompt(p, shot, style):
    return (f"{style}. {_text(shot['picture'] or shot['slide']['heading'], 500).rstrip('.')}. One clear main subject in the middle of the frame, simple uncluttered background, "
            "correct anatomy and proportions. One single full-frame picture, not a collage. No text, no letters, no captions, no logos.")


def outline(p):
    out = [p["title"].upper(), p["logline"]]
    for sc in p["scenes"]:
        out.append(f"\n\n{sc['title'].upper()}")
        for s in sc["shots"]:
            d = s["slide"]
            out.append(f"\n{d['heading']}" + (f"  [{d['number']}]" if d["number"] else ""))
            out += [f"  - {x}" for x in d["points"]] + [f"  - {b['label']}: {b['value']:g}" for b in d["bars"]]
            out.append(f"  {s['narration']}")
    return "\n".join(out)


# ---- the animated video ------------------------------------------------------------------------------------------

def _c(rgb):
    """RRGGBB to the subtitle engine's BBGGRR."""
    return f"&H{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&"


def _ev(a, b, text, layer=1, left=0, right=0):
    return f"Dialogue: {layer},{media.ass_time(a)},{media.ass_time(b)},S,,{int(left)},{int(right)},0,,{text}\n"


def _box(x, y, w, h, colour, tags=""):
    return rf"{{\an7\pos({x:.0f},{y:.0f})\bord0\shad0\1c{_c(colour)}{tags}\p1}}m 0 0 l {w:.0f} 0 {w:.0f} {h:.0f} 0 {h:.0f}{{\p0}}"


def reveal(points, say, start, length):
    """When each point appears: just as the narrator gets to it, otherwise evenly."""
    said = re.findall(r"[\w'’-]+", (say or "").lower())
    out, at = [], 0
    for i, t in enumerate(points):
        want = {w for w in re.findall(r"[\w'’-]+", t.lower()) if len(w) > 3}
        even = i / max(1, len(points)) * 0.85
        hit = next((k for k in range(at, len(said)) if said[k] in want), None) if want else None
        share = hit / len(said) if hit is not None and abs(hit / len(said) - even) < 0.3 else even
        when = max(start + share * length - 0.2, (out[-1] + 0.5) if out else start)
        out.append(round(when, 2))
        at = hit + 1 if hit is not None else at
    return out


def captions(say, start, length):
    """The narration as short subtitles, each shown while it is spoken."""
    rows, row = [], []
    for word in (say or "").split():
        row.append(word)
        if len(row) >= 11 or len(row) >= 4 and word[-1] in ".!?;:,":
            rows, row = rows + [" ".join(row)], []
    rows += [" ".join(row)] if row else []
    total, out, at = sum(map(len, rows)) or 1, [], start
    for t in rows:
        d = length * len(t) / total
        out.append((round(at, 2), round(at + d, 2), t))
        at += d
    return out


def _lines(text, width, size):
    """About how many lines a text needs. Letters are roughly half as wide as they are high."""
    n, room = 1, 0.0
    for word in text.split():
        w = (len(word) + 1) * size * 0.44
        if room + w > width and room:
            n, room = n + 1, 0.0
        room += w
    return n


def _fit(rows, width, height, biggest):
    """The largest unit size at which rows of (text, relative size, space above) fit."""
    u = biggest
    while u > biggest * 0.4:
        if sum(_lines(t, width, u * k) * u * k * 1.05 + u * gap for t, k, gap in rows) <= height:
            break
        u *= 0.95
    return max(u, biggest * 0.4)


def frame(o, slide, w, h, pic=True):
    """Where the picture goes: (x, y, width, height), and where the words go. None = the picture fills the slide."""
    lay, low = slide["layout"], 0.12 if o.get("subtitles") else 0         # subtitles keep the bottom for themselves
    if lay in ("cover", "end", "quote", "picture"):
        return (0, 0, w, h), None
    if not pic:
        return (0, 0, w, h), (w * 0.08, h * 0.1, w * 0.84, h * (0.78 - low))
    if w > h:
        pw = int(w * 0.46) // 2 * 2
        return (w - pw, 0, pw, h), (w * 0.06, h * 0.1, w - pw - w * 0.12, h * (0.78 - low))
    ph = int(h * 0.44) // 2 * 2
    return (0, 0, w, ph), (w * 0.07, ph + h * 0.035, w * 0.86, h - ph - h * (0.09 + low * 0.8))


def art(o, slide, w, h, secs, times, k=0, n=1, pic=True):
    """Every word and shape on the slide, with its movement, as subtitles."""
    _, bg, ink, soft, accent = THEMES.get(o.get("theme"), THEMES["night"])
    lay, u0, out, low = slide["layout"], min(w, h), [], 0.12 if o.get("subtitles") else 0
    end, fade = secs, rf"\fad(350,{int(FADE * 1000)})"
    x = lambda t: media.ass_text(t)        # noqa: E731
    head, pts = slide["heading"], slide["points"]
    if lay in ("cover", "end", "quote"):
        out.append(_ev(0, end, _box(0, 0, w, h, bg, rf"\1a&H{'50' if lay != 'quote' else '40'}&"), 0))
        room = w * 0.76
        sub = [slide.get("sub") or ""] if lay == "cover" else pts
        u = _fit([(head, 1, 0)] + [(t, 0.42, 0.35) for t in sub if t], room, h * 0.62, u0 / (6.4 if lay != "quote" else 7.6))
        rows = rf"\N{{\fs{u * 0.35:.0f}}} \N" .join([""] + [rf"{{\fs{u * 0.42:.0f}\b0\1c{_c(soft)}\alpha&HFF&\t({int(1000 * (times[i] if lay == 'end' and i < len(times) else 1.1 + i * 0.5))},{int(1000 * (times[i] if lay == 'end' and i < len(times) else 1.1 + i * 0.5)) + 450},\alpha&H00&)}}" + x(t)
                                                             for i, t in enumerate(sub) if t])
        out.append(_ev(0.25, end, rf"{{\an5\move({w / 2:.0f},{h / 2 + u * 0.5:.0f},{w / 2:.0f},{h / 2:.0f},0,650){fade}\fs{u:.0f}\b1\1c{_c(ink)}}}" + x(head) + rows, 2, w * 0.12, w * 0.12))
        out.append(_ev(0.3, end, rf"{{\an5\pos({w / 2:.0f},{h * 0.17:.0f})\bord0\shad0\1c{_c(accent)}\fscx0\t(200,900,\fscx100){fade}\p1}}m 0 0 l {u0 * 0.22:.0f} 0 {u0 * 0.22:.0f} {u0 * 0.011:.0f} 0 {u0 * 0.011:.0f}{{\p0}}"))
        if lay == "cover" and o.get("presenter"):
            out.append(_ev(1.6, end, rf"{{\an2\pos({w / 2:.0f},{h * (0.9 - low):.0f}){fade}\fs{u0 / 17:.0f}\b0\1c{_c(ink)}}}" + x(o["presenter"]), 2))
    elif lay == "picture":
        size = _fit([(head, 1, 0)] + [(t, 0.6, 0.2) for t in pts[:1]], w * 0.84, h * 0.2, u0 / 11)
        tall = h * (0.26 + low)
        out.append(_ev(0.3, end, rf"{{\an7\move(0,{h:.0f},0,{h - tall:.0f},0,600)\bord0\shad0\1c{_c(bg)}\1a&H30&\p1}}m 0 0 l {w} 0 {w} {tall:.0f} 0 {tall:.0f}{{\p0}}", 0))
        out.append(_ev(0.7, end, rf"{{\an4\pos({w * 0.07:.0f},{h - h * low - h * 0.13:.0f}){fade}\fs{size:.0f}\b1\1c{_c(ink)}}}" + x(head) + (rf"\N{{\fs{size * 0.6:.0f}\b0\1c{_c(soft)}}}" + x(pts[0]) if pts else ""), 2, 0, w * 0.08))
    else:
        _, (tx, ty, tw, th) = frame(o, slide, w, h, pic)
        out.append(_ev(0, end, _box(tx, ty, u0 * 0.1, u0 * 0.011, accent, r"\fscx0\t(150,800,\fscx100)")))
        ty, th = ty + u0 * 0.04, th - u0 * 0.04
        move = rf"\move({tx - u0 * 0.06:.0f},{{y:.0f}},{tx:.0f},{{y:.0f}},0,550)"
        right = w - tx - tw
        if lay == "chart":
            u = _fit([(head, 1, 0)], tw, th * 0.24, u0 / 8.2)
            out.append(_ev(0.15, end, rf"{{\an7{move.format(y=ty)}{fade}\fs{u:.0f}\b1\1c{_c(ink)}}}" + x(head), 2, 0, right))
            top = ty + _lines(head, tw, u) * u * 1.05 + u0 * 0.04
            step = (ty + th - top) / len(slide["bars"])
            most, fs = max(b["value"] for b in slide["bars"]) or 1, min(step * 0.34, u0 / 16)
            for i, b in enumerate(slide["bars"]):
                y, at = top + i * step, 0.7 + i * 0.45
                out.append(_ev(at, end, rf"{{\an7\pos({tx:.0f},{y:.0f}){fade}\fs{fs:.0f}\b0\1c{_c(ink)}}}" + x(b["label"]), 2, 0, right))
                out.append(_ev(at, end, _box(tx, y + fs * 1.45, tw * 0.8, step * 0.3, soft, r"\1a&HD0&"), 1))
                out.append(_ev(at, end, _box(tx, y + fs * 1.45, max(2, tw * 0.8 * b["value"] / most), step * 0.3, accent, r"\fscx0\t(100,950,0.5,\fscx100)"), 2))
                out.append(_ev(at + 0.8, end, rf"{{\an4\pos({tx + tw * 0.82:.0f},{y + fs * 1.45 + step * 0.15:.0f}){fade}\fs{fs * 1.15:.0f}\b1\1c{_c(ink)}}}{b['value']:g}", 2))
        else:
            rows = ([(slide["number"], 2.3, 0)] if lay == "number" else []) + [(head, 1, 0)] + [(t, 0.62, 0.42) for t in pts]
            u = _fit(rows, tw, th, u0 / (7.4 if lay != "number" else 8.6))
            text = ""
            if lay == "number":
                text += rf"{{\fs{u * 2.3:.0f}\b1\1c{_c(accent)}\fscx70\fscy70\t(0,320,\fscx106\fscy106)\t(320,480,\fscx100\fscy100)}}" + x(slide["number"]) + r"\N{\r}"
            text += rf"{{\fs{u:.0f}\b1\1c{_c(ink)}}}" + x(head)
            for t, at in zip(pts, times):
                ms = int(1000 * max(0, at - 0.15))
                text += rf"\N{{\fs{u * 0.42:.0f}}} \N{{\fs{u * 0.62:.0f}\b0\alpha&HFF&\blur8\1c{_c(accent)}\t({ms},{ms + 450},\alpha&H00&\blur0)}}•{{\1c{_c(ink)}}}  " + x(t)
            tall = sum(_lines(t, tw, u * z) * u * z * 1.05 + u * g for t, z, g in rows)
            y = ty + max(0, (th - tall) * 0.4)
            out.append(_ev(0.15, end, rf"{{\an7{move.format(y=y)}{fade}}}" + text, 2, 0, right))
    out.append(_ev(0, end, _box(0, h - u0 * 0.008, w, u0 * 0.008, accent, rf"\fscx{100 * k / n:.2f}\t(0,{int(secs * 1000)},\fscx{100 * (k + 1) / n:.2f})"), 3))
    return "".join(out)


def render(o, shot, picture, clip, out, secs, speech, w, h, k=0, n=1, sub="", tmp=None, cancelled=None):
    """One slide as a silent video. picture / clip may be missing: then the words stand on the plain background."""
    slide = {**shot["slide"], "sub": sub}
    _, bg, _, _, accent = THEMES.get(o.get("theme"), THEMES["night"])
    (x, y, pw, ph), _ = frame(o, slide, w, h, bool(clip or picture))
    out = Path(out)
    times = reveal(slide["points"], shot["narration"], 0.6, max(1.0, speech or secs - 1.5))
    ass = out.with_suffix(".ass")
    ass.write_text(media.ass_header(w, h).replace("[Events]", "Style: S,Segoe UI,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n[Events]")
                   + art(o, slide, w, h, secs, times, k, n, bool(clip or picture)), encoding="utf-8")
    base = ["-f", "lavfi", "-i", f"gradients=s={w // 4}x{h // 4}:r={media.FPS}:d={secs:.3f}:c0=0x{bg}:c1=0x{_mix(bg, accent, 0.16)}:n=2:speed=0.012"]
    chain, src = f"[0:v]scale={w}:{h},setsar=1[bg];", "[bg]"
    if clip or picture:
        if clip:                        # a short clip runs forwards and backwards for as long as the slide lasts
            half = min(5.0, media.probe(clip)["seconds"])
            base += ["-i", clip]
            chain += (f"[1:v]trim=0:{half:.3f},setpts=PTS-STARTPTS,{media.cover(pw, ph)},fps={media.FPS},split[a][b];[b]reverse[r];[a][r]concat,loop=-1:size={int(half * media.FPS) * 2 + 4}:start=0,"
                      f"setpts=N/{media.FPS}/TB,format=yuva420p,")
        else:
            from . import director
            still = media.still_clip(picture, out.with_suffix(".still.mp4"), secs, pw, ph, director.MOVE.get(shot["camera"], "push_in"), cancelled)
            base += ["-i", still]
            chain += "[1:v]format=yuva420p,"
        slide_in = f"{x}+{int(w * 0.05)}*pow(max(0\\,1-t/0.7)\\,3)" if pw < w else f"{x}"
        chain += f"fade=t=in:d=0.4:alpha=1,fade=t=out:st={max(0, secs - FADE):.3f}:d={FADE}:alpha=1[p];[bg][p]overlay=x='{slide_in}':y={y}:eof_action=repeat[v0];"
        src = "[v0]"
    media.ffmpeg([*base, "-filter_complex", f"{chain}{src}{media.subs(ass)},format=yuv420p[v]", "-map", "[v]", "-t", f"{secs:.3f}", "-r", media.FPS, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", out], secs, None, cancelled)
    return out


def _mix(a, b, part):
    return "".join(f"{round(int(a[i:i + 2], 16) * (1 - part) + int(b[i:i + 2], 16) * part):02X}" for i in (0, 2, 4))


# ---- PowerPoint --------------------------------------------------------------------------------------------------

NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
KIND = "application/vnd.openxmlformats-officedocument.presentationml."
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def _shape(i, name, x, y, w, h, body, fill="", anchor="ctr"):
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{name}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="{int(x)}" y="{int(y)}"/><a:ext cx="{int(w)}" cy="{int(h)}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill or "<a:noFill/>"}<a:ln><a:noFill/></a:ln></p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" anchor="{anchor}"><a:normAutofit/></a:bodyPr><a:lstStyle/>{body or "<a:p><a:endParaRPr/></a:p>"}</p:txBody></p:sp>')


def _para(text, pt, colour, bold=False, align="l", bullet="", gap=0):
    mark = f'<a:buClr><a:srgbClr val="{bullet}"/></a:buClr><a:buFont typeface="Arial"/><a:buChar char="•"/>' if bullet else "<a:buNone/>"
    pad = f' marL="{int(pt * 12700 * 1.1)}" indent="-{int(pt * 12700 * 1.1)}"' if bullet else ""
    return (f'<a:p><a:pPr algn="{align}"{pad}><a:spcBef><a:spcPts val="{int(gap * 100)}"/></a:spcBef>{mark}</a:pPr>'
            f'<a:r><a:rPr lang="en-US" sz="{int(pt * 100)}" b="{int(bold)}"><a:solidFill><a:srgbClr val="{colour}"/></a:solidFill></a:rPr><a:t>{escape(text)}</a:t></a:r></a:p>')


def _solid(rgb, alpha=100):
    return f'<a:solidFill><a:srgbClr val="{rgb}"><a:alpha val="{alpha * 1000}"/></a:srgbClr></a:solidFill>'


def _pptx_slide(o, s, picture, w, h):
    _, bg, ink, soft, accent = THEMES.get(o.get("theme"), THEMES["night"])
    d, k, sp, i = s["slide"], min(w, h) / 12700, [], 10            # k = the short side in points
    lay = d["layout"]
    (px, py, pw, ph), words = frame({**o, "subtitles": False}, d, w, h, bool(picture))
    if picture:
        pic_w, pic_h = picture[1]
        cut = max(0, 1 - (pw / ph) / (pic_w / pic_h)) / 2, max(0, 1 - (pic_w / pic_h) / (pw / ph)) / 2
        sp.append(f'<p:pic><p:nvPicPr><p:cNvPr id="2" name="Picture" descr="{escape(s["picture"][:200], {chr(34): "&quot;"})}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rId2"/>'
                  f'<a:srcRect l="{int(cut[0] * 1e5)}" t="{int(cut[1] * 1e5)}" r="{int(cut[0] * 1e5)}" b="{int(cut[1] * 1e5)}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                  f'<p:spPr><a:xfrm><a:off x="{int(px)}" y="{int(py)}"/><a:ext cx="{int(pw)}" cy="{int(ph)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')
    if lay in ("cover", "end", "quote"):
        if picture:
            sp.append(_shape(3, "Shade", 0, 0, w, h, "", _solid(bg, 70)))
        rows = [d.get("sub") or ""] if lay == "cover" else d["points"]
        sp.append(_shape(4, "Line", w / 2 - w * 0.06, h * 0.17, w * 0.12, h * 0.011, "", _solid(accent)))
        sp.append(_shape(5, "Title", w * 0.12, h * 0.2, w * 0.76, h * 0.6, _para(d["heading"], k * (0.09 if lay != "quote" else 0.07), ink, True, "ctr") + "".join(_para(t, k * 0.042, soft, align="ctr", gap=k * 0.02) for t in rows if t)))
        if lay == "cover" and o.get("presenter"):
            sp.append(_shape(6, "Presenter", w * 0.12, h * 0.86, w * 0.76, h * 0.06, _para(o["presenter"], k * 0.034, ink, align="ctr")))
    elif lay == "picture":
        sp.append(_shape(3, "Strip", 0, h * 0.74, w, h * 0.26, "", _solid(bg, 82)))
        sp.append(_shape(5, "Title", w * 0.07, h * 0.76, w * 0.86, h * 0.21, _para(d["heading"], k * 0.055, ink, True) + "".join(_para(t, k * 0.034, soft, gap=k * 0.008) for t in d["points"][:1])))
    else:
        tx, ty, tw, th = words
        sp.append(_shape(4, "Line", tx, ty, min(w, h) * 0.1, h * 0.011, "", _solid(accent)))
        if lay == "chart":
            sp.append(_shape(5, "Title", tx, ty + h * 0.03, tw, th * 0.22, _para(d["heading"], k * 0.055, ink, True), anchor="t"))
            most, step = max(b["value"] for b in d["bars"]) or 1, th * 0.72 / len(d["bars"])
            for j, b in enumerate(d["bars"]):
                y = ty + th * 0.28 + j * step
                sp.append(_shape(i, f"Label {j + 1}", tx, y, tw, step * 0.4, _para(f"{b['label']}: {b['value']:g}", k * 0.034, ink)))
                sp.append(_shape(i + 1, f"Bar {j + 1}", tx, y + step * 0.45, max(1, tw * b["value"] / most), step * 0.32, "", _solid(accent)))
                i += 2
        else:
            body = (_para(d["number"], k * 0.15, accent, True) if lay == "number" else "") + _para(d["heading"], k * 0.075, ink, True) + "".join(_para(t, k * 0.047, ink, bullet=accent, gap=k * 0.018) for t in d["points"])
            sp.append(_shape(5, "Title and points", tx, ty + h * 0.04, tw, th - h * 0.04, body))
    return (f'{XML}<p:sld {NS}><p:cSld><p:bg><p:bgPr>{_solid(bg)}<a:effectLst/></p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f'<p:grpSpPr/>{"".join(sp)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr><p:transition spd="med"><p:push dir="l"/></p:transition></p:sld>')


def _notes(text):
    return (f'{XML}<p:notes {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/><a:t>{escape(text)}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')


def _rels(rows):
    return XML + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(f'<Relationship Id="{i}" Type="{REL}{t}" Target="{to}"/>' for i, t, to in rows) + "</Relationships>"


def powerpoint(p, out):
    """A real PowerPoint file: every word can be changed there, and what the narrator says is in the notes."""
    rows = [s for _, s in store.shots(p) if s.get("slide")]
    if not rows:
        raise StudioError("Write the slides first.")
    ew, eh = store.EXPORT[p["options"]["aspect"]]
    w, h = ew * 6350, eh * 6350             # 1920 x 1080 becomes 13.33 x 7.5 inches, PowerPoint's own wide size
    out = Path(out)
    tmp = out.with_suffix(".tmp")
    with zipfile.ZipFile(WEB / "deck.zip") as base, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        types, ids, links = "", "", ""
        for i, s in enumerate(rows, 1):
            pic, rel = None, [("rId1", "slideLayout", "../slideLayouts/slideLayout7.xml"), ("rId3", "notesSlide", f"../notesSlides/notesSlide{i}.xml")]
            if s["image"]:
                src = store.media(p["id"], s["image"])
                jpg = out.with_name(f"{out.stem}-{i}.tmp.jpg")
                try:                    # PowerPoint can't show WebP
                    media.ffmpeg(["-i", src, "-vf", "scale='min(1920,iw)':-2", "-frames:v", "1", "-q:v", "3", jpg])
                    info = media.probe(jpg)
                    pic = (f"image{i}.jpg", (info["width"], info["height"]))
                    z.write(jpg, f"ppt/media/{pic[0]}")
                finally:
                    jpg.unlink(missing_ok=True)
                rel.append(("rId2", "image", f"../media/{pic[0]}"))
            sub = {**s, "slide": {**s["slide"], "sub": p["logline"]}}
            z.writestr(f"ppt/slides/slide{i}.xml", _pptx_slide(p["options"], sub, pic, w, h))
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", _rels(rel))
            z.writestr(f"ppt/notesSlides/notesSlide{i}.xml", _notes(s["narration"]))
            z.writestr(f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels", _rels([("rId1", "notesMaster", "../notesMasters/notesMaster1.xml"), ("rId2", "slide", f"../slides/slide{i}.xml")]))
            types += f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{KIND}slide+xml"/><Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{KIND}notesSlide+xml"/>'
            ids += f'<p:sldId id="{255 + i}" r:id="rId{1000 + i}"/>'
            links += f'<Relationship Id="rId{1000 + i}" Type="{REL}slide" Target="slides/slide{i}.xml"/>'
        for name in base.namelist():
            data = base.read(name)
            if name == "[Content_Types].xml":
                data = data.decode().replace("</Types>", types + "</Types>").encode()
            elif name == "ppt/presentation.xml":
                data = re.sub(r"<p:sldSz[^>]*/>", f'<p:sldIdLst>{ids}</p:sldIdLst><p:sldSz cx="{w}" cy="{h}"/>', data.decode()).encode()
            elif name == "ppt/_rels/presentation.xml.rels":
                data = data.decode().replace("</Relationships>", links + "</Relationships>").encode()
            elif name == "docProps/core.xml":
                data = data.decode().replace("TITLE", escape(p["title"] or "Presentation")).encode()
            z.writestr(name, data)
    tmp.replace(out)
    return out
