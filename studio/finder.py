"""Finding a story: ideas from the AI director, encyclopedia articles, and old tales that are free to use."""
import re
import time
import urllib.parse

from . import llm
from .config import StudioError, data_dir, http, write_json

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
