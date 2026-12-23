"""Finding a story: ideas from the AI director, encyclopedia articles, and old tales that are free to use."""
import html
import io
import json
import random
import re
import threading
import time
import urllib.parse
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

from . import llm
from .config import WEB, StudioError, data_dir, http, write_json

SITES = {"wikipedia": ("Wikipedia", "https://en.wikipedia.org"), "tales": ("Old tales (Wikisource)", "https://en.wikisource.org")}
IDEAS = {"type": "object", "properties": {"ideas": {"type": "array", "items": {
    "type": "object", "properties": {"title": {"type": "string"}, "story": {"type": "string"}}, "required": ["title", "story"]}}}, "required": ["ideas"]}


def _get(site, **q):
    q = {"action": "query", "format": "json", "formatversion": 2, **q}
    try:
        return http(f"{SITES[site][1]}/w/api.php?" + urllib.parse.urlencode(q), timeout=25)
    except StudioError as e:
        raise StudioError(f"{SITES[site][0]} can't be reached. Check the internet connection. ({e})") from None


def clean(text):
    text = re.sub(r"<[^>]+>", "", text or "").replace("&quot;", '"').replace("&#039;", "'").replace("&amp;", "&").replace("&nbsp;", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def search(site, words):
    words = str(words or "").strip()[:200]
    if not words:
        raise StudioError("Type what the story should be about.")
    if site not in SITES:
        raise StudioError("Unknown place to search.")
    pages = _get(site, list="search", srsearch=words, srlimit=12, srprop="snippet|size").get("query", {}).get("search", [])
    return [{"id": p["pageid"], "title": p["title"], "text": clean(p.get("snippet")) + "…",
             "url": f"{SITES[site][1]}/wiki/" + urllib.parse.quote(p["title"].replace(" ", "_"))} for p in pages]


def read(site, page):
    """One article or tale as plain text, short enough for the director to read. A contents page gives its list of tales instead."""
    if site not in SITES:
        raise StudioError("Unknown place to search.")
    v = _get(site, pageids=int(page), prop="extracts", explaintext=1, exsectionformat="plain")
    rows = v.get("query", {}).get("pages") or [{}]
    title, text = rows[0].get("title", ""), clean(rows[0].get("extract"))
    if site == "tales":
        links = _get(site, generator="links", pageids=int(page), gpllimit=100, gplnamespace=0).get("query", {}).get("pages", [])
        inside = [{"id": p["pageid"], "title": p["title"].split("/", 1)[1]} for p in links
                  if p.get("pageid") and p["title"].startswith(title.split("/")[0] + "/") and p["title"] != title]
        if len(text) < 900 and inside:
            return {"title": title, "text": "", "inside": inside}
    if len(text) < 80:
        raise StudioError("There's no readable story on that page. Try another one.")
    return {"title": title.split("/")[-1], "text": re.sub(r"\n{3,}", "\n\n", text)[:7000], "inside": []}


def ideas(words, ctx):
    """Five original stories about a subject, from whichever director is chosen in Settings."""
    def check(v):
        rows = [{"title": clean(x["title"])[:90], "text": clean(x["story"])[:1500]} for x in v["ideas"] if len(str(x.get("story", ""))) > 60]
        if len(rows) < 3:
            raise StudioError("There were fewer than three usable ideas.")
        return rows[:6]
    rows = llm.ask("You invent gripping short film stories with strong conflict, a twist and a satisfying ending. All people are fictional.",
                   f"Give 5 different story ideas about: {words}\nEach story is one paragraph of 60 to 110 words that names the characters and says "
                   "what goes wrong and how it ends. Unless the subject says otherwise, set them in modern West Africa.",
                   IDEAS, check, lambda n: ctx.progress(min(0.95, n / 4500), "Thinking of stories"), ctx.cancelled)
    write_json(data_dir() / "ideas.json", {"words": words, "ideas": rows, "made": time.time()})


# ---- the shelf: ready stories to start from ----------------------------------------------------------------------

# African Storybook texts, collected at github.com/global-asp/asp-source. Each file names its writer and licence.
BOOKS = "b5c3d5b2266ad936e5f20fa878e839b32b02b4ba"
RAW = f"https://raw.githubusercontent.com/global-asp/asp-source/{BOOKS}/en/"
LIST = f"https://api.github.com/repos/global-asp/asp-source/contents/en?ref={BOOKS}"
_shelf = threading.RLock()
STORY = {"type": "object", "properties": {"title": {"type": "string"}, "story": {"type": "string"}}, "required": ["title", "story"]}
SIZES = {"short": "90 to 140", "medium": "180 to 260", "long": "350 to 480"}


def document(name, data):
    """The words of a text or Word file."""
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if z.getinfo("word/document.xml").file_size > 30 * 2**20:
                    raise StudioError("That document is too long.")
                x = z.read("word/document.xml").decode("utf-8", "replace")
        except (KeyError, zipfile.BadZipFile):
            raise StudioError("That Word file can't be read. Save it again as .docx, or as plain text.") from None
        x = re.sub(r"<w:tab/>", " ", re.sub(r"<w:br[^>]*/>|</w:p>", "\n", x))
        text = html.unescape(re.sub(r"<[^>]+>", "", x))
    elif ext in ("txt", "md", "srt", "fountain"):
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
        if ext == "srt":
            text = re.sub(r"(?m)^\d+\s*$|^\d\d:\d\d:.*$", "", text)
    else:
        raise StudioError("Choose a Word file (.docx) or a text file (.txt).")
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n"))).strip()
    if not text:
        raise StudioError("There are no words in that file.")
    return {"title": re.sub(r"[_-]+", " ", name.rsplit(".", 1)[0]).strip()[:120], "text": text[:20000], "cut": len(text) > 20000}


def _saved():
    try:
        return json.loads((data_dir() / "stories.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"stories": [], "hidden": []}


def shelf():
    v = _saved()
    ready = json.loads((WEB / "stories.json").read_text(encoding="utf-8"))
    return v["stories"] + [s for s in ready if s["id"] not in v["hidden"]]


def keep(s):
    """Add a story, or save the user's changes to one."""
    title, text = clean(s.get("title"))[:120], clean(s.get("text"))[:8000]
    if len(text) < 20:
        raise StudioError("Write a little more of the story first.")
    with _shelf:
        v = _saved()
        old = next((x for x in v["stories"] if x["id"] == s.get("id")), None)
        if old:
            old.update(title=title or old["title"], text=text)
            row = old
        else:
            row = {"id": uuid.uuid4().hex[:10], "title": title or "Untitled story", "text": text, "from": str(s.get("from") or "mine")[:20],
                   "credit": str(s.get("credit") or "")[:300], "url": str(s.get("url") or "")[:300], "made": time.time()}
            v["stories"].insert(0, row)
        write_json(data_dir() / "stories.json", v)
        return row


def drop(sid):
    with _shelf:
        v = _saved()
        left = [s for s in v["stories"] if s["id"] != sid]
        if len(left) == len(v["stories"]):
            v["hidden"].append(sid)             # one that came with the app
        v["stories"] = left
        write_json(data_dir() / "stories.json", v)


def book(name, text):
    """One storybook as plain text, or None when it is too short or its licence doesn't allow films that earn money."""
    lines = text.replace("\r", "").splitlines()
    facts = dict(re.findall(r"^\* (\w+): (.+)$", text, re.M))
    if facts.get("License", "").strip("[] ").upper().replace(" ", "-") not in ("CC-BY", "CC-BY-4.0", "CC-BY-3.0"):
        return None
    title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), "")
    pages = re.split(r"^##\s*$", "\n".join(ln for ln in lines if not ln.startswith(("# ", "* "))), flags=re.M)
    body = "\n\n".join(p for p in (" ".join(x.split()) for x in pages) if p)
    if not title or len(body) < 700:
        return None
    return {"title": title, "text": body, "from": "internet", "url": f"https://github.com/global-asp/asp-source/blob/{BOOKS}/en/{name}",
            "credit": f"Text: {facts.get('Text', 'African Storybook')}. African Storybook, CC BY"}


def pull(n=8):
    """Bring in ready stories nobody has seen here yet."""
    index = data_dir() / "story-list.json"
    try:
        names = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        try:
            names = [r["name"] for r in http(LIST, timeout=30) if r["name"].endswith(".md") and r["size"] > 900]
        except StudioError as e:
            raise StudioError(f"The story collection can't be reached. Check the internet connection. ({e})") from None
        write_json(index, names)
    have = {s["url"].rsplit("/", 1)[-1] for s in _saved()["stories"] if s.get("url")}
    names = [x for x in names if x not in have]
    random.shuffle(names)

    def one(name):
        try:
            return book(name, http(RAW + urllib.parse.quote(name), timeout=25, raw=True).decode("utf-8", "replace"))
        except StudioError:
            return None
    found = []
    while names and len(found) < n:
        some, names = names[:n * 2], names[n * 2:]
        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(one, some))
        found += [r for r in rows if r]
        if not any(rows):
            break
    if not found:
        raise StudioError("No new stories could be brought in just now. Try again later.")
    for r in reversed(found[:n]):
        keep(r)
    return len(found[:n])


def write(ask, ctx):
    """A whole story from a title or a rough idea."""
    def check(v):
        text = clean(v["story"])
        if len(text.split()) < 60:
            raise StudioError("The story was too short.")
        return clean(v["title"])[:120], text[:6000]
    wish = [f"Title: {ask['title']}" if ask["title"] else "Choose a strong title.",
            f"The writer's rough idea, which you must follow: {ask['rough']}" if ask["rough"] else "Invent the story from the title.",
            f"Feeling: {ask['feel']}." if ask["feel"] else "", f"Setting: {ask['place']}." if ask["place"] else "Unless the idea says otherwise, set it in modern West Africa.",
            f"Ending: {ask['end']}." if ask["end"] else "", f"Length: {SIZES.get(ask['size'], SIZES['medium'])} words, in short paragraphs."]
    title, text = llm.ask("You are a gifted storyteller who writes gripping stories for short drama films. All people are fictional.",
                          "Write one complete story in prose. Keep every name and event from the writer's idea and invent what is missing: named characters, what each "
                          "one wants, a conflict that grows, a turning point and a clear ending. Only things a camera can show.\n" + "\n".join(x for x in wish if x),
                          STORY, check, lambda n: ctx.progress(min(0.95, n / 2200), "Writing your story"), ctx.cancelled)
    return keep({"title": ask["title"] or title, "text": text, "from": "written"})
