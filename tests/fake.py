"""A stand-in FreeVideo, ComfyUI, Ollama and Gemini, so the whole app can be tested without a graphics card."""
import base64
import json
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from studio import media

TMP = Path(tempfile.mkdtemp(prefix="aims-fake-"))
SEEN = {"graphs": [], "jobs": [], "auth_fail": 0, "released": 0, "uploads": 0, "chats": 0, "bye": threading.Event()}
FAIL = {"video": 0, "image": 0, "bad_json": 0}
(TMP / "token").write_text("secret-token")


def picture(name="p.png", color="0x885522", w=1344, h=768):
    f = TMP / name
    media.ffmpeg(["-f", "lavfi", "-i", f"color={color}:s={w}x{h}", "-vf", "drawgrid=w=96:h=96:c=white@0.4", "-frames:v", "1", f])
    return f.read_bytes()


def clip(w, h, secs):
    f = TMP / f"c{w}x{h}x{secs}.mp4"
    if not f.exists():
        media.ffmpeg(["-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r=24:d={secs}", "-f", "lavfi", "-i", f"sine=300:d={secs}:r=32000",
                      "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", f])
    return f.read_bytes()


PNG = None
BIBLE = {"title": "The Price of Pride", "logline": "A wife leaves too soon.", "characters": [
    {"name": "Emeka", "gender": "male", "role": "husband", "look": "A tall man of 38 with a short beard.", "clothes": "a navy polo shirt", "tag": "the man in the navy polo", "voice": "deep and tired"},
    {"name": "Linda", "gender": "female", "role": "wife", "look": "A woman of 32 with shoulder-length hair.", "clothes": "a patterned blouse", "tag": "the woman in the patterned blouse", "voice": "sharp"}],
    "locations": [{"name": "Living room", "description": "Cream walls, brown sofa, barred window."}],
    "scenes": [{"title": "The letter", "location": "living room", "time": "morning", "mood": "tense", "characters": ["emeka", "Linda (wife)"], "summary": "He tells her."},
               {"title": "The return", "location": "Living room", "time": "evening", "mood": "bitter", "characters": ["Emeka"], "summary": "She returns."}]}
SHOTS = {"shots": [
    {"framing": "wide shot", "camera": "static", "characters": ["Emeka", "Linda"], "picture": "He stands by the door, she sits.", "action": "He lowers his head.", "lines": [{"speaker": "EMEKA", "text": "They let me go today.", "emotion": "quiet"}], "narration": "", "sound": "A fan hums."},
    {"framing": "close-up", "camera": "slow push in", "characters": ["Linda"], "picture": "Her face, angry.", "action": "She looks up.", "lines": [{"speaker": "Linda", "text": "So what are we going to eat now, Emeka? Your pride? Your big dreams? I married a man with a future, not a man who sits on my sofa counting excuses every single day.", "emotion": "angry"}], "narration": "", "sound": ""}]}

PLAN = {"title": "Save on a small income", "subtitle": "Three habits", "sections": [{"title": "Start", "summary": "Why and how."}]}
SLIDES = {"slides": [
    {"layout": "points", "heading": "Hello", "points": [], "say": "Welcome. Today you learn to save.", "picture": "A market", "number": "", "bars": []},
    {"layout": "points", "heading": "Save first", "points": ["Start small.", "- Keep going"], "say": "Start small today. Then keep going every week.", "picture": "A jar of coins", "number": "", "bars": []},
    {"layout": "chart", "heading": "Where it goes", "points": [], "say": "Food takes the most.", "picture": "Food", "number": "", "bars": [{"label": "Food", "value": 45}, {"label": "Rent", "value": "30"}, {"label": "Bad", "value": "x"}]},
    {"layout": "number", "heading": "No number given", "points": ["One"], "say": "One thing.", "picture": "One", "number": "", "bars": []},
    {"layout": "points", "heading": "Start today", "points": ["Do it now"], "say": "Do it now. Thank you.", "picture": "Sunrise", "number": "", "bars": []}]}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, v, status=200, raw=False):
        b = v if raw else json.dumps(v).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def handle_any(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        p, api = self.path.split("?")[0], "/freevideo/agent/v1"
        if p == api + "/connect":
            return self.out({"token_file": str(TMP / "token")})
        if p.startswith(api):
            if self.headers.get("Authorization") != "Bearer secret-token":
                SEEN["auth_fail"] += 1
                return self.out({"error": {"code": "unauthorized", "message": "no"}}, 401)
            if p == api:
                return self.out({"version": "0.7.6"})
            if p == api + "/media":
                assert b"filename=" in body
                SEEN["uploads"] += 1
                return self.out({"file": f"freevideo/up{SEEN['uploads']}.png"})
            if p == api + "/gpu/release":
                SEEN["released"] += 1
                return self.out({"released": True})
            if p == api + "/jobs":
                spec = json.loads(body)
                SEEN["jobs"].append(spec)
                return self.out({"job": {"id": f"j{len(SEEN['jobs']):012x}"}})
            m = re.fullmatch(api + r"/jobs/j([0-9a-f]{12})", p)
            if m:
                spec = SEEN["jobs"][int(m[1], 16) - 1]
                kind = "image" if spec.get("kind") == "image" else "video"
                if FAIL[kind]:
                    FAIL[kind] -= 1
                    return self.out({"id": m[0], "status": "failed", "error": {"message": f"Out of memory {len(SEEN['jobs'])}.", "next": "Use a smaller size."}})
                if kind == "image":
                    return self.out({"status": "succeeded", "result": {"file": "x.png", "url": api + "/files/p.png"}})
                return self.out({"status": "succeeded", "result": {"video": {"url": f"{api}/files/v/{spec['width']}/{spec['height']}/{spec['seconds']}"}}})
            if p == api + "/files/p.png":
                return self.out(PNG, raw=True)
            m = re.search(r"/files/v/(\d+)/(\d+)/([\d.]+)", p)
            if m:
                return self.out(clip(int(m[1]), int(m[2]), float(m[3])), raw=True)
        if p == "/ws":                      # as ComfyUI: a ping, a picture, then a message in two parts
            self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n" + b"\x89\x02hi")
            SEEN["pong"] = self.rfile.read(8)
            text = json.dumps({"type": "progress_state", "data": {"prompt_id": "far", "nodes": {"1": {"state": "finished", "value": 1, "max": 1}, "2": {"state": "running", "value": 4, "max": 8}}}}).encode()
            self.wfile.write(b"\x82\x03\x00\x01\x02" + bytes([1, 20]) + text[:20] + bytes([0x80, 126]) + (len(text) - 20).to_bytes(2, "big") + text[20:])
            SEEN["bye"].wait(5)
            self.close_connection = True
            return None
        if p == "/system_stats":
            return self.out({"system": {"comfyui_version": "0.49.0"}})
        if p.startswith("/object_info/"):
            return self.out({p.rsplit("/", 1)[1]: {"input": {"required": {}}}})
        if p == "/upload/image":
            return self.out({"name": "in.png", "subfolder": ""})
        if p == "/prompt":
            SEEN["graphs"].append(json.loads(body)["prompt"])
            return self.out({"prompt_id": f"g{len(SEEN['graphs'])}"})
        if p == "/queue":
            return self.out({"queue_running": [], "queue_pending": []})
        if p.startswith("/history/"):
            return self.out({p.rsplit("/", 1)[1]: {"status": {"status_str": "success"}, "outputs": {"save": {"images": [
                {"filename": p.rsplit("/", 1)[1] + ".mp4", "subfolder": "", "type": "output"}]}}}})
        if p == "/view":
            g = SEEN["graphs"][-1]
            size = g["empty"]["inputs"] if "empty" in g else g["cond"]["inputs"]
            k = 2 if "empty" in g else 1
            return self.out(clip(size["width"] * k, size["height"] * k, round(size["length"] / 24, 2)), raw=True)
        if p == "/api/tags":
            return self.out({"models": [{"name": "qwen3.5:9b"}, {"name": "qwen4:35b-a3b"}]})
        if p == "/api/ps":
            return self.out({"models": []})
        if p == "/api/chat":
            SEEN["chats"] += 1
            v = json.loads(body)
            if FAIL["bad_json"]:
                FAIL["bad_json"] -= 1
                text = "Sure! {\"title\": "
            else:
                text = json.dumps({"title": "The Red Book", "story": "Farouk opens the red book and finds his own name in it. " * 9} if "story" in v["format"]["properties"] else PLAN if "sections" in v["format"]["properties"] else SLIDES if "slides" in v["format"]["properties"] else SHOTS if "shots" in v["format"]["properties"] else BIBLE if "scenes" in v["format"]["properties"] else {"ideas": [
                    {"title": f"Idea {i}", "story": "Amaka finds a letter that proves the shop is hers, and her uncle will do anything to hide it."} for i in range(5)]})
            return self.out(b"".join(json.dumps({"message": {"content": text[i:i + 200]}, "done": i + 200 >= len(text)}).encode() + b"\n"
                                     for i in range(0, len(text), 200)), raw=True)
        if p.endswith(":generateContent"):
            return self.out({"candidates": [{"content": {"parts": [{"thought": True, "text": "hm"}, {"inlineData": {"data": base64.b64encode(PNG).decode()}}]}}]})
        self.out({"error": "nope"}, 404)

    do_GET = do_POST = handle_any


def start():
    global PNG
    PNG = picture()
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_address[1]}"
