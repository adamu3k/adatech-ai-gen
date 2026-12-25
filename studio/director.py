"""The AI director: story -> cast, places, scenes, shots -> the exact prompts for pictures and video."""
import json
import re

from . import llm, slides, store, voice
from .config import StudioError

STYLES = {
    "nollywood": ("Nollywood drama", "Photorealistic live-action still from a modern Nigerian Nollywood family drama, shot on a digital cinema camera with a 35mm lens, natural window light, warm realistic colours, true-to-life dark skin tones with visible pores, real fabrics, lived-in West African setting"),
    "ghana": ("Ghanaian drama", "Photorealistic live-action still from a modern Ghanaian television drama, digital cinema camera, 35mm lens, natural daylight, warm realistic colours, true-to-life dark skin tones with visible pores, real fabrics, lived-in Ghanaian setting"),
    "epic": ("Village / epic", "Photorealistic live-action still from a traditional West African village epic film, digital cinema camera, golden natural light, earth tones, mud-brick compounds, handwoven cloth, coral beads, realistic dark skin tones, rich detail"),
    "cinematic": ("Hollywood cinematic", "Photorealistic cinematic film still, anamorphic lens, dramatic motivated lighting, shallow depth of field, rich contrast, realistic skin texture"),
    "animation3d": ("3D animation", "High-quality 3D animated feature film still, expressive stylised characters, soft global illumination, detailed materials, vibrant colours"),
    "cartoon": ("2D cartoon", "Clean 2D animated cartoon still, bold outlines, flat bright colours, expressive characters, detailed painted background"),
    "documentary": ("Documentary", "Photorealistic documentary photograph, available light, handheld 24mm lens, honest natural colours, real people and places"),
    "custom": ("My own style", ""),
}
STYLES = {**STYLES, **slides.STYLES}
FRAMINGS = ["wide shot", "medium-wide shot", "medium two-shot", "medium shot", "over-the-shoulder shot", "close-up", "insert detail shot"]
CAMERAS = ["static", "slow push in", "slow pull out", "slow pan left", "slow pan right", "gentle handheld", "tracking"]
MOVE = {"slow push in": "push_in", "slow pull out": "pull_out", "slow pan left": "pan_left", "slow pan right": "pan_right",
        "tracking": "pan_right", "static": "push_in", "gentle handheld": "push_in"}

T = {"type": "string"}


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props)}


def _arr(items):
    return {"type": "array", "items": items}


LINE = _obj(speaker=T, text=T, emotion=T)
SHOT = _obj(framing={"type": "string", "enum": FRAMINGS}, camera={"type": "string", "enum": CAMERAS}, characters=_arr(T),
            picture=T, action=T, lines=_arr(LINE), narration=T, sound=T)
SCENE = _obj(title=T, location=T, time=T, mood=T, characters=_arr(T), summary=T)
CHARACTER = _obj(name=T, gender={"type": "string", "enum": ["male", "female"]}, role=T, look=T, clothes=T, tag=T, voice=T)
BIBLE = _obj(title=T, logline=T, characters=_arr(CHARACTER), locations=_arr(_obj(name=T, description=T)), scenes=_arr(SCENE))
SHOTS = _obj(shots=_arr(SHOT))
FULL = _obj(title=T, logline=T, characters=_arr(CHARACTER), locations=_arr(_obj(name=T, description=T)),
            scenes=_arr(_obj(**SCENE["properties"], **SHOTS["properties"])))

RULES = """You are an award-winning film director and screenwriter who makes gripping, emotional dramas.
You turn a short story into a filmable plan for AI picture and video tools. The tools know nothing about the story, so every description must be concrete and visible.
Rules:
- Show conflict, emotion and turning points. Every scene changes something. Open with a hook; end with a strong payoff.
- Characters: at most 8, with short names. "look" is face, age, build, skin tone and hair, in one sentence. "clothes" is one exact outfit with colours. "tag" is a short way to recognise them on screen, such as "the tall man in the navy polo shirt". "voice" is age, pitch and tone. All characters are fictional.
- Locations: at most 8. Describe the room or place exactly: walls, furniture, windows, light, objects. Reuse the same location names in the scenes.
- Write descriptions in English."""

SHOT_RULES = """Shot rules:
- Each shot is one continuous 4 to 10 second take with one clear action. Start a scene with a wide or medium-wide shot, then vary: medium, over-the-shoulder, close-up on feelings.
- "picture" describes the frozen first frame: who is where (left, right, sitting, standing), pose, facial expression, what they hold. No movement, no camera words.
- "action" describes what moves during the shot, small and believable.
- At most 3 characters in a shot. "characters" lists exactly the people visible.
- "lines": what is spoken in this shot, at most 2 lines and at most 20 words in all. Natural, sharp dialogue. The speaker must be visible. Leave it empty for silent shots.
- "narration" is an off-screen storyteller; leave it empty unless asked for.
- "sound" is ambience and effects, no music."""


def style_text(o):
    return (o["style_text"].strip() if o["style"] == "custom" else STYLES.get(o["style"], STYLES["nollywood"])[1]) or STYLES["cinematic"][1]


def plan_size(o):
    if o.get("kind") == "slides":
        return slides.size(o)
    shots = max(3, round(o["minutes"] * 60 / 6))
    scenes = min(40, max(1, round(shots / 7)))
    return scenes, max(3, min(16, round(shots / scenes)))


def _brief(p):
    o = p["options"]
    lang = f"Dialogue and narration language: {o['language']}" + (f", as spoken in {o['accent']}" if o["accent"] else "")
    return (f"STORY:\n{p['story']}\n\nLook: {style_text(o)}\n{lang}. Everything else in English.\n"
            f"Narration: {'yes, a storyteller links the scenes' if o['narration'] else 'no'}.")


def _text(v, limit=900):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:limit]


def _name_match(name, rows):
    """Small models write 'emeka', 'Emeka (husband)' or 'Mr. Emeka': find who they mean."""
    n = _text(name).lower()
    if not n:
        return None
    for r in rows:
        if r["name"].lower() == n:
            return r
    words = set(re.findall(r"\w+", n))
    for r in rows:
        have = set(re.findall(r"\w+", r["name"].lower())) - {"mr", "mrs", "the", "dr", "chief", "mama", "papa"}
        if have and have & words:
            return r
    return None


def make_bible(v, p):
    chars, locs, scenes = [], [], []
    for c in v.get("characters") or []:
        name = _text(c.get("name"), 40)
        if name and not any(x["name"].lower() == name.lower() for x in chars):
            gender = "female" if str(c.get("gender", "")).lower().startswith("f") else "male"
            chars.append({"id": store.new_id(), "name": name, "gender": gender, "role": _text(c.get("role"), 200),
                          "look": _text(c.get("look"), 500), "clothes": _text(c.get("clothes"), 300),
                          "tag": _text(c.get("tag"), 120) or f"the {'woman' if gender == 'female' else 'man'}",
                          "voice": _text(c.get("voice"), 160), "voice_id": "", "voice_file": "", "image": "", "seed": 0})
    for x in v.get("locations") or []:
        name = _text(x.get("name"), 60)
        if name and not any(y["name"].lower() == name.lower() for y in locs):
            locs.append({"id": store.new_id(), "name": name, "description": _text(x.get("description"), 700), "image": ""})
    for x in v.get("scenes") or []:
        loc = _name_match(x.get("location"), locs)
        if not loc:
            loc = {"id": store.new_id(), "name": _text(x.get("location"), 60) or "Main location",
                   "description": _text(x.get("location"), 300), "image": ""}
            locs.append(loc)
        who = [m["id"] for m in (_name_match(n, chars) for n in x.get("characters") or []) if m]
        scenes.append({"id": store.new_id(), "title": _text(x.get("title"), 90) or "Scene", "location": loc["id"],
                       "time": _text(x.get("time"), 40) or "day", "mood": _text(x.get("mood"), 120),
                       "summary": _text(x.get("summary"), 900), "characters": list(dict.fromkeys(who)), "shots": []})
    if not scenes:
        raise StudioError("There were no scenes.")
    if not chars and p["options"]["style"] != "documentary":
        raise StudioError("There were no characters.")
    voice.cast(chars)
    return {"title": _text(v.get("title"), 90), "logline": _text(v.get("logline"), 400), "characters": chars,
            "locations": locs, "scenes": scenes}


def words(t):
    return len(re.findall(r"[\w'’-]+", t or ""))


def shot_seconds(lines, narration=""):
    """Long enough for the words at a natural pace, 4 to 10 seconds."""
    spoken = sum(words(x["text"]) for x in lines) / 2.4 + 0.7 * len(lines)
    need = max(spoken + 0.8 if lines else 5.0, words(narration) / 2.5 + 0.8 if narration else 0)
    return min(10.0, max(4.0, round(need * 2) / 2))


def _pieces(text, limit=20):
    """Long speeches are cut at sentences, then commas, so each part fits one shot."""
    out, now = [], ""
    for bit in re.split(r"(?<=[.!?…])\s+", text):
        for part in ([bit] if words(bit) <= limit else re.split(r"(?<=[,;:])\s+", bit)):
            w = part.split()
            for chunk in [" ".join(w[i:i + limit]) for i in range(0, len(w), limit)] or []:
                if now and words(now) + words(chunk) > limit:
                    out.append(now)
                    now = chunk
                else:
                    now = f"{now} {chunk}".strip()
    return out + ([now] if now else [])


def make_shots(v, p, scene):
    chars, out = p["characters"], []
    for s in v.get("shots") or []:
        lines = []
        for ln in s.get("lines") or []:
            who, text = _name_match(ln.get("speaker"), chars), _text(ln.get("text"), 900).strip('"“” ')
            if who and text:
                lines += [{"speaker": who["id"], "text": t, "emotion": _text(ln.get("emotion"), 60)} for t in _pieces(text)]
        who = [m["id"] for m in (_name_match(n, chars) for n in s.get("characters") or []) if m]
        who = list(dict.fromkeys(who + [x["speaker"] for x in lines]))
        shot = {"framing": s.get("framing") if s.get("framing") in FRAMINGS else "medium shot",
                "camera": s.get("camera") if s.get("camera") in CAMERAS else "static",
                "picture": _text(s.get("picture")), "action": _text(s.get("action")), "sound": _text(s.get("sound"), 300),
                "narration": _text(s.get("narration"), 400) if p["options"]["narration"] else ""}
        if not shot["picture"] and not shot["action"]:
            continue
        groups, now = [], []
        for x in lines:
            if now and (len(now) == 2 or sum(words(y["text"]) for y in now) + words(x["text"]) > 21):
                groups.append(now)
                now = []
            now.append(x)
        groups.append(now)
        for i, g in enumerate(groups):          # a long exchange becomes several shots
            speaker = [x["speaker"] for x in g]
            seen = (speaker + [w for w in who if w not in speaker])[:3]
            out.append(new_shot({**shot, "lines": g, "characters": sorted(seen, key=who.index),
                                 "narration": shot["narration"] if not i else "",
                                 "framing": shot["framing"] if not i else ("close-up" if i % 2 else "medium shot")}))
    if not out:
        raise StudioError("There were no usable shots.")
    return out


def new_shot(values=None):
    s = {"id": store.new_id(), "framing": "medium shot", "camera": "static", "characters": [], "picture": "", "action": "",
         "lines": [], "narration": "", "sound": "", "image_prompt": "", "video_prompt": "", "image": "", "clip": "",
         "clip_kind": "", "animate": True, "seed": 0, "seconds": 5.0, "clip_seconds": 0}
    s.update(values or {})
    s["seconds"] = shot_seconds(s["lines"], s["narration"])
    return s


def write_bible(p, on_text, cancelled):
    if slides.is_deck(p):
        return slides.write_plan(p, on_text, cancelled)
    n, _ = plan_size(p["options"])
    user = (_brief(p) + f"\n\nPlan the whole film in exactly {n} scene{'s' if n > 1 else ''} in story order"
            f" (about {p['options']['minutes']:g} minutes). Give the title, logline, characters, locations and scenes. No shots yet.")
    return llm.ask(RULES, user, BIBLE, lambda v: make_bible(v, p), on_text, cancelled)


def _context(p, scene):
    loc = store.find(p["locations"], scene["location"], "location")
    i = p["scenes"].index(scene)
    cast = "\n".join(f"- {c['name']} ({c['gender']}, {c['role']}): {c['look']} Wears {c['clothes']}" for c in p["characters"])
    near = "\n".join(f"{j + 1}. {s['title']}: {s['summary']}" for j, s in enumerate(p["scenes"]) if abs(j - i) <= 2)
    return (f"Film: {p['title']}. {p['logline']}\n\nCHARACTERS:\n{cast}\n\nSCENES AROUND THIS ONE:\n{near}\n\n"
            f"NOW SCENE {i + 1} of {len(p['scenes'])}: {scene['title']}\nPlace: {loc['name']}. {loc['description']}\nTime: {scene['time']}. "
            f"Mood: {scene['mood']}\nWhat happens: {scene['summary']}\n")


def write_shots(p, scene, on_text, cancelled, note=""):
    if slides.is_deck(p):
        return slides.write_slides(p, scene, on_text, cancelled, note)
    _, k = plan_size(p["options"])
    user = _brief(p) + "\n\n" + _context(p, scene)
    if note:
        user += "\nCURRENT SHOTS:\n" + json.dumps(script_scene(p, scene)["shots"], ensure_ascii=False) + \
                f"\n\nDIRECTOR'S NOTE, follow it closely: {note}\nWrite this scene again with about {max(k, len(scene['shots']))} shots."
    else:
        user += f"\nWrite this scene as {k} shots with dialogue."
    return llm.ask(RULES + "\n" + SHOT_RULES, user, SHOTS, lambda v: make_shots(v, p, scene), on_text, cancelled)


def script_scene(p, scene):
    name = {c["id"]: c["name"] for c in p["characters"]}
    return {"title": scene["title"], "summary": scene["summary"], "shots": [
        {k: s[k] for k in ("framing", "camera", "picture", "action", "narration", "sound")} |
        {"characters": [name.get(c, "") for c in s["characters"]],
         "lines": [{"speaker": name.get(x["speaker"], ""), "text": x["text"], "emotion": x["emotion"]} for x in s["lines"]]}
        for s in scene["shots"]]}


def handoff(p):
    """One prompt for any chatbot (Gemini, ChatGPT, Claude): paste it there, bring the answer back."""
    if slides.is_deck(p):
        return slides.handoff(p)
    n, k = plan_size(p["options"])
    return (f"{RULES}\n{SHOT_RULES}\n\n{_brief(p)}\n\nPlan the whole film in {n} scenes of about {k} shots each "
            f"(about {p['options']['minutes']:g} minutes).\nAnswer with one JSON object only, in a code block, matching this JSON Schema:\n{json.dumps(FULL)}")


def apply_full(p, text):
    v = llm.parse_json(text)
    if slides.is_deck(p):
        return apply_bible(p, slides.apply_full(p, v))
    b = make_bible(v, p)
    q = {**p, **b}
    for scene, raw in zip(b["scenes"], v["scenes"]):
        try:
            scene["shots"] = make_shots(raw, q, scene)
        except StudioError:
            pass                    # the app's own director can write this scene afterwards
    apply_bible(p, b)


def apply_bible(p, b):
    if p.get("user_title"):
        b = {**b, "title": p["title"]}
    p.update(b)
    p.update(script_ok=False, images_ok=False)


# ---- prompts -----------------------------------------------------------------------------------------------

def dot(text):
    """A clean sentence end, whatever the director wrote."""
    text = (text or "").strip().rstrip(".,; ")
    return text + ("" if not text or text[-1] in "!?\"" else ".")


def cast_prompt(p, c):
    return (f"{style_text(p['options'])}. Character reference sheet of one person, three views side by side on a plain light-grey studio "
            f"background: on the left a large head-and-shoulders portrait facing the camera, in the middle the full body from the front, "
            f"on the right the full body from the side. The same person in all three views, identical face, hair and clothes. "
            f"{dot(c['look'])} Wearing {dot(c['clothes'])} Neutral expression, even soft light. No text, no labels, no borders.")


def image_refs(p, scene, shot):
    """[(picture, what it shows)]: the people in the shot first, then the place."""
    refs = [(c["image"], c["name"]) for c in p["characters"] if c["id"] in shot["characters"] and c["image"]]
    loc = store.find(p["locations"], scene["location"], "location")
    if loc["image"] and loc["image"] != shot["image"]:
        refs.append((loc["image"], "@place"))
    return refs[:4]


def image_prompt(p, scene, shot, refs=None):
    if shot["image_prompt"].strip():
        return shot["image_prompt"].strip()
    if shot.get("slide"):
        return slides.picture_prompt(p, shot, style_text(p["options"]))
    refs = image_refs(p, scene, shot) if refs is None else refs
    loc = store.find(p["locations"], scene["location"], "location")
    people = [c for c in p["characters"] if c["id"] in shot["characters"]]
    n = len(people)
    out = [f"{style_text(p['options'])}.", f"{shot['framing'].capitalize()}, {scene['time']}."]
    out.append(f"Place: {loc['name']}. {dot(loc['description'])}")
    for c in people:
        out.append(f"{c['name']}: {dot(c['look'])} Wearing {dot(c['clothes'])}")
    out.append(f"In this frame: {dot(shot['picture'] or shot['action'])}")
    if scene["mood"]:
        out.append(f"Mood: {scene['mood']}.")
    for i, (_, who) in enumerate(refs, 1):
        out.append(f"Image {i} shows the same place: keep its walls, furniture and light, but use this shot's own framing and people."
                   if who == "@place" else f"Image {i} is the reference for {who}: keep exactly this face, hair and clothes.")
    out.append((f"Exactly {n} {'person' if n == 1 else 'people'} in the picture, each appearing once." if n else "No people in the picture.")
               + " One single full-frame picture, not a collage. No text, no captions, no logos.")
    return " ".join(x.strip() for x in out if x.strip())


def _speech(p, shot, tags, voices):
    o, out, number = p["options"], [], {}
    chars = {c["id"]: c for c in p["characters"]}
    for x in shot["lines"]:
        c = chars.get(x["speaker"])
        if not c:
            continue
        who = tags[c["id"]]
        if c["id"] not in number:
            number[c["id"]] = len(number) + 1
            kind = "the voice of " + voices[c["id"]] if c["id"] in voices else (c["voice"] or f"a natural {c['gender']} voice")
            who = who[:1].upper() + who[1:] + f" (S{number[c['id']]}), with {kind}" + (f" and a {o['accent']} accent" if o["accent"] else "") + ","
        else:
            who += f" (S{number[c['id']]})"
        mood = f" {x['emotion'].lower()}," if x["emotion"] else ""
        if o["sound"] == "model":
            out.append(f"{who}{mood} says: <d>[{o['language']}] {x['text']}</d>")
        else:
            out.append(f"{tags[c['id']]}{mood} talks with natural mouth movement.")
    if number and o["sound"] == "model":
        out.append("Only the person speaking moves their lips; everyone else listens with closed lips.")
    return " ".join(out)


def video_prompt(p, scene, shot, refs=(), voice_ids=()):
    """MiniMax H3's own prompt format. refs / voice_ids: characters whose sheets / voice clips go along."""
    if shot["video_prompt"].strip():
        return shot["video_prompt"].strip()
    if shot.get("slide"):
        shot = {**shot, "action": shot["action"] or "Gentle, natural movement of the main subject; everything else stays calm."}
    o = p["options"]
    people = [c for c in p["characters"] if c["id"] in shot["characters"]]
    sound = shot["sound"] or f"Quiet natural room tone, {scene['time']}."
    cam = {"static": "The camera is a static shot.", "gentle handheld": "The camera is gently handheld with small amplitude.",
           "tracking": "The camera tracks with the movement at slow speed."}.get(shot["camera"], f"The camera makes a {shot['camera']} with small amplitude.")
    n = len(people)
    count = f"Exactly {n} {'person' if n == 1 else 'people'} on screen, each appearing once." if n else ""
    ending = "Natural breathing, blinking and small gestures. No cut. No subtitles, no on-screen text."
    look = "Live-action, cinematic" if o["style"] in ("nollywood", "ghana", "epic", "cinematic", "documentary") else style_text(o).split(",")[0]
    if not voice_ids:
        tags = {c["id"]: c["tag"] for c in people}
        body = (f"[Shot 1] {look}, a {shot['framing']}. The video starts exactly on <Picture 1> and keeps its people, faces, clothes, place and light. "
                f"{dot(shot['action'])} {_speech(p, shot, tags, {})} {cam} {count} {ending}")
        return f"integrated_multimodal_description: {_text(body, 4000)}\n\noverall_soundscape: {sound}\n\nnon_diegetic_music: N/A"
    tags = {c["id"]: f"<Subject {i}>" for i, c in enumerate(people, 1)}
    pic = {cid: i for i, cid in enumerate(refs, 2)}
    aud = {cid: f"<Audio {i}>" for i, cid in enumerate(voice_ids, 1)}
    defs, keep = [], ["<Picture 1>: keep - the opening frame, its staging, place and light."]
    for i, c in enumerate(people, 1):
        t = [f"<Picture {pic[c['id']]}> shows its appearance"] if c["id"] in pic else []
        t += [f"{aud[c['id']]} is its voice"] if c["id"] in aud else []
        defs.append(f"<Subject {i}> is {c['name']}: {c['look'].rstrip('.')}, wearing {c['clothes'].rstrip('.')}." + (" " + "; ".join(t) + "." if t else ""))
        if c["id"] in aud:
            keep.append(f"{aud[c['id']]}: reference - the target references the voice timbre of {aud[c['id']]} for <Subject {i}>'s lines.")
    body = f"[Shot 1] {look}, a {shot['framing']} that opens on <Picture 1>. {dot(shot['action'])} {_speech(p, shot, tags, aud)} {cam} {count} {ending}"
    return (f"subject_definitions: {' '.join(defs)}\n\nsummary: {_text(shot['action'] or shot['picture'], 400)}\n\nretention_analysis:\n"
            + "\n".join(keep) + f"\n\ndetailed_description:\n{_text(body, 4000)}\n\noverall_soundscape: {sound}\n\nnon_diegetic_music: N/A")


def ltx_prompt(p, scene, shot):
    """LTX-2.5 wants one flowing paragraph in the present tense, with spoken words in quotation marks."""
    if shot["video_prompt"].strip():
        return shot["video_prompt"].strip()
    if shot.get("slide"):
        shot = {**shot, "action": shot["action"] or "Gentle, natural movement of the main subject; everything else stays calm."}
    o, people = p["options"], [c for c in p["characters"] if c["id"] in shot["characters"]]
    chars = {c["id"]: c for c in people}
    cam = {"static": "The camera stays still.", "gentle handheld": "The camera is handheld and moves very slightly.",
           "tracking": "The camera slowly follows the movement."}.get(shot["camera"], f"The camera makes a {shot['camera']}.")
    out = [f"{style_text(o).split(',')[0]}, {shot['framing']}, {scene['time']}. The video begins on the given picture and keeps its people, faces, clothes, place and light.",
           dot(shot["picture"]), dot(shot["action"])]
    for x in shot["lines"]:
        c = chars.get(x["speaker"])
        if not c:
            continue
        who = c["tag"][:1].upper() + c["tag"][1:]
        if o["sound"] == "model":
            sound = c["voice"] or f"natural {c['gender']}"
            out.append(f"{who} speaks{' in a ' + x['emotion'].lower() + ' way' if x['emotion'] else ''}, voice: {sound.rstrip('.')}"
                       + (f", {o['accent']} accent" if o["accent"] else "") + f", in {o['language']}: \"{x['text']}\"")
        else:
            out.append(f"{who} talks with natural mouth movement.")
    if shot["lines"]:
        out.append("Only the person speaking moves their lips.")
    out += [cam, f"Sound: {dot(shot['sound'] or 'quiet natural room tone')} No music.", "One continuous shot without cuts, subtitles or text on screen."]
    return " ".join(x for x in out if x)


def screenplay(p):
    """The script as people read it."""
    if slides.is_deck(p):
        return slides.outline(p)
    name = {c["id"]: c["name"] for c in p["characters"]}
    loc = {x["id"]: x["name"] for x in p["locations"]}
    out = [f"{p['title'].upper()}\n\n{p['logline']}\n\nCAST"] + [f"{c['name']}: {dot(c['role'])} {dot(c['look'])}" for c in p["characters"]]
    for i, s in enumerate(p["scenes"], 1):
        out.append(f"\n\nSCENE {i}: {s['title'].upper()}\n{loc.get(s['location'], '')}, {s['time']}\n{s['summary']}")
        for j, h in enumerate(s["shots"], 1):
            out.append(f"\n[{i}.{j} {h['framing']}, {h['seconds']:g} s] {dot(h['picture'])} {dot(h['action'])}")
            out += [f"NARRATOR: {h['narration']}"] * bool(h["narration"])
            out += [f"{name.get(x['speaker'], '?').upper()}{' (' + x['emotion'] + ')' if x['emotion'] else ''}: {x['text']}" for x in h["lines"]]
    return "\n".join(out)


def picture_prompts(p):
    """Everything to draw, in order, with file names: for Gemini or any other picture tool."""
    rows = [{"id": c["id"], "kind": "cast", "label": "CAST_" + re.sub(r"\W+", "", c["name"]), "title": c["name"],
             "prompt": cast_prompt(p, c), "image": c["image"], "attach": []} for c in p["characters"]]
    names = {c["image"]: "CAST_" + re.sub(r"\W+", "", c["name"]) for c in p["characters"] if c["image"]}
    for scene, s in store.shots(p):
        refs = image_refs(p, scene, s)
        rows.append({"id": s["id"], "kind": "shot", "label": store.label(p, s["id"]), "title": scene["title"],
                     "prompt": image_prompt(p, scene, s, refs), "image": s["image"],
                     "attach": [{"image": f, "name": names.get(f, "PLACE") if w != "@place" else "PLACE"} for f, w in refs]})
    return rows
