"""End-to-end checks with pretend engines.  python -m unittest tests.test_app"""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

DATA = tempfile.mkdtemp(prefix="aims-test-")
os.environ["ADATECH_DATA"] = DATA

from studio import catalog, config, director, finder, hardware, models, llm, media, server, services, slides, store, update, voice, workflow      # noqa: E402
from studio.engines import comfy, freevideo, vulkan                                  # noqa: E402
from tests import fake                                                               # noqa: E402

STORY = "Emeka loses his job and Linda leaves him."


def tone(text, out, voice_id="", speed=1.0):
    out.parent.mkdir(parents=True, exist_ok=True)
    secs = max(0.6, len(text.split()) / 2.5)
    media.ffmpeg(["-f", "lavfi", "-i", f"sine=220:d={secs}:r=24000", out])
    return secs


class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = fake.start()
        config.save_settings({"freevideo_url": cls.url, "ollama_url": cls.url, "comfy_url": "http://127.0.0.1:9"})
        voice.say, voice.ready = tone, lambda: True
        cls.srv, cls.base = server.start(0)

    @classmethod
    def tearDownClass(cls):
        server.stop(cls.srv)
        shutil.rmtree(DATA, ignore_errors=True)

    def setUp(self):
        fake.SEEN["jobs"].clear()
        fake.FAIL.update(video=0, image=0, bad_json=0)
        config.save_settings({"image_engine": "freevideo", "video_engine": "freevideo", "cool_down": False})      # this computer's real card may be hot

    def api(self, name, **b):
        return config.http(self.base + "api/" + name, b, {"X-Studio": "1"}, timeout=60)

    def wait(self, pid, stages, secs=220):
        end = time.time() + secs
        while time.time() < end:
            v = self.api("project", id=pid)
            if v["project"]["stage"] in stages and not any(j["status"] in ("queued", "running") for j in v["jobs"]):
                return v["project"]
            time.sleep(0.2)
        self.fail(f"stuck at {v['project']['stage']}: {v['project']['notice']} {v['jobs'][-3:]}")

    def test_story_to_film_with_approvals(self):
        pid = self.api("create", story=STORY, options={"minutes": 0.5, "quality": "draft", "same_voices": True}, autopilot=True)["id"]
        p = self.wait(pid, ["review_script"])
        self.assertEqual([len(s["shots"]) for s in p["scenes"]], [3, 3], "the long speech becomes two shots")
        self.assertTrue(all(director.words(x["text"]) <= 21 for _, s in store.shots(p) for x in s["lines"]))
        self.assertEqual(p["scenes"][0]["shots"][0]["label"], "S01_SH01")
        self.api("approve", id=pid, what="script")
        p = self.wait(pid, ["review_images"])
        self.assertTrue(all(s["image"] for _, s in store.shots(p)) and all(c["image"] for c in p["characters"]))
        pics = [j for j in fake.SEEN["jobs"] if j.get("kind") == "image"]
        self.assertEqual([len(j.get("images", [])) for j in pics[:3]], [0, 0, 2], "cast first, then shots with their faces")
        self.api("approve", id=pid, what="images")
        p = self.wait(pid, ["done"])
        vids = [j for j in fake.SEEN["jobs"] if j.get("kind") != "image"]
        self.assertEqual(len(vids), 6)
        self.assertIn("first", vids[0]["media"])
        self.assertIn("<d>[English] They let me go today.</d>", vids[0]["prompt"])
        later = [v for v in vids[1:] if "references" in v["media"]]
        self.assertTrue(later and "<Audio 1> is its voice" in later[0]["prompt"], "the first voice is reused")
        self.assertTrue(all(v["width"] % 32 == 0 and 4 <= v["seconds"] <= 10 for v in vids))
        film = p["films"][0]
        info = media.probe(store.media(pid, film["file"]))
        self.assertEqual((info["width"], info["height"], info["audio"], film["stills"]), (1920, 1080, True, 0))
        want = 3 + sum(s["clip_seconds"] for _, s in store.shots(p))
        self.assertAlmostEqual(info["seconds"], want, delta=0.6)
        self.assertIn("They let me go today.", store.media(pid, film["srt"]).read_text(encoding="utf-8"))

    def test_failed_clips_retry_then_fall_back_to_stills(self):
        pid = self.api("create", story=STORY, options={"minutes": 0.25, "quality": "draft", "approve_script": False, "approve_images": False,
                                                       "title_card": False, "export": "720p"})["id"]
        fake.FAIL["video"] = 2
        self.api("autopilot", id=pid)
        p = self.wait(pid, ["done"])
        self.assertEqual(p["films"][0]["stills"], 1)
        self.assertIn("moving stills", p["notice"])

    def test_gemini_by_hand(self):
        config.save_settings({"image_engine": "manual", "video_engine": "motion"})
        pid = self.api("create", story=STORY, options={"minutes": 0.25, "aspect": "9:16", "sound": "kokoro", "approve_script": False,
                                                       "approve_images": False, "music_volume": 20, "export": "720p"})["id"]
        self.api("autopilot", id=pid)
        self.wait(pid, ["gemini"])
        rows = self.api("prompts", id=pid)["prompts"]
        self.assertEqual(rows[0]["label"], "CAST_Emeka")
        with self.assertRaises(config.HttpError):
            self.api("image_link", id=pid, target=rows[0]["id"], url="file:///c:/windows/win.ini")
        with self.assertRaises(config.HttpError):
            config.http(f"{self.base}api/upload?id={pid}&kind=picture&target={rows[0]['id']}", b"not a picture", {"X-Studio": "1"})
        wav = config.data_dir() / "m.wav"
        media.ffmpeg(["-f", "lavfi", "-i", "sine=110:d=4", wav])
        config.http(f"{self.base}api/upload?id={pid}&kind=music&name=m.wav", wav.read_bytes(), {"X-Studio": "1"})
        for r in rows:
            config.http(f"{self.base}api/upload?id={pid}&kind=picture&target={r['id']}", fake.PNG, {"X-Studio": "1"})
        p = self.wait(pid, ["done"])
        info = media.probe(store.media(pid, p["films"][0]["file"]))
        self.assertEqual((info["width"], info["height"]), (720, 1280))
        self.assertGreater(p["films"][0]["stills"], 0)

    def test_paste_script_from_a_chatbot(self):
        pid = self.api("create", story=STORY)["id"]
        self.assertIn("JSON Schema", self.api("handoff", id=pid)["text"])
        full = {**fake.BIBLE, "scenes": [{**s, **fake.SHOTS} for s in fake.BIBLE["scenes"]]}
        r = self.api("import_script", id=pid, text="Here you go!\n```json\n" + json.dumps(full) + "\n```")
        self.assertEqual((r["scenes"], r["shots"]), (2, 6))
        self.assertIn("SCENE 1", self.api("screenplay", id=pid)["text"])
        p = self.api("project", id=pid)["project"]
        a, b = p["scenes"][0]["shots"][:2]
        self.api("edit", id=pid, kind="shot", target=a["id"], values={"action": "He sits.", "lines": [], "seconds": 6})
        self.api("shot_op", id=pid, target=a["id"], op="down")
        q = self.api("project", id=pid)["project"]["scenes"][0]["shots"]
        self.assertEqual((q[0]["id"], q[1]["action"], q[1]["seconds"]), (b["id"], "He sits.", 6))
        self.api("delete", id=pid)
        self.assertTrue(any((store.projects_dir() / ".trash").iterdir()), "deleting keeps a copy")

    def test_director_recovers_from_bad_answers(self):
        fake.FAIL["bad_json"] = 2
        p = store.create("", STORY)
        self.assertEqual(len(director.write_bible(p, lambda n: None, lambda: False)["scenes"]), 2)
        self.assertEqual(llm.pick_model(llm.ollama_models()), "qwen3.5:9b", "not the one too big for 8 GB")

    def test_only_this_app_can_use_the_server(self):
        for headers in ({}, {"X-Studio": "1", "Host": "evil.example"}):
            with self.assertRaises(config.HttpError) as e:
                config.http(self.base + "api/state", {}, headers)
            self.assertEqual(e.exception.status, 403)
        pid = self.api("create", story=STORY)["id"]
        for bad in (f"media/{pid}/../../settings.json", f"media/{pid}/%2e%2e/%2e%2e/settings.json", "../app.py", "%2e%2e/app.py"):
            with self.assertRaises(config.HttpError):
                config.http(self.base + bad, raw=True)
        self.api("settings", values={"gemini_key": "top-secret"})
        s = json.dumps(self.api("settings"))
        self.assertNotIn("top-secret", s)
        self.assertIn('"gemini_key_set": true', s)
        self.api("settings", values={"gemini_key": ""})

    def test_phone_needs_the_key(self):
        """Other devices see only the sign-in page until they give the key, and never the parts that belong to the computer."""
        import http.client
        config.save_settings({"share_port": 18791})
        self.api("share", on=True)
        try:
            port, key = server._remote.server_address[1], config.settings()["share_key"]

            def ask(method, path, body=None, cookie=""):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                c.request(method, path, body and json.dumps(body), {"X-Studio": "1", **({"Cookie": cookie} if cookie else {})})
                r = c.getresponse()
                return r.status, r.read().decode("utf-8", "replace"), r.getheader("Set-Cookie") or ""
            self.assertIn("Type the key", ask("GET", "/")[1])
            for path in ("/app.js", "/index.html/../app.js", "/media/x/y.mp4", "/login.html/../../app.py"):
                self.assertNotEqual(ask("GET", path)[0], 200, path)
            self.assertEqual(ask("POST", "/api/state", {})[0], 401)
            self.assertEqual(ask("POST", "/api/state", {}, "adatech=" + "0" * 64)[0], 401)
            self.assertEqual(ask("POST", "/api/sign_in", {"key": "WRONG"})[0], 401)
            status, _, cookie = ask("POST", "/api/sign_in", {"key": key.lower().replace("-", " ")})
            self.assertEqual(status, 200)
            self.assertTrue("HttpOnly" in cookie and "SameSite=Strict" in cookie and key not in cookie)
            cookie = cookie.split(";")[0]
            self.assertIn('data-remote="1"', ask("GET", "/", cookie=cookie)[1])
            status, text, _ = ask("POST", "/api/state", {}, cookie)
            self.assertTrue(status == 200 and "projects" in text)
            self.assertEqual(ask("POST", "/api/share", {"on": True}, cookie)[0], 400)
            before = config.settings()
            status, text, _ = ask("POST", "/api/settings", {"values": {"projects_dir": "C:/x", "share_key": "A", "max_temp": 80}}, cookie)
            after = config.settings()
            self.assertEqual((after["projects_dir"], after["share_key"], after["max_temp"]), (before["projects_dir"], key, 80))
            self.assertNotIn(key, text)
            for _ in range(9):
                last = ask("POST", "/api/sign_in", {"key": "NO"})[0]
            self.assertEqual(last, 429)
            self.api("share", on=True, fresh=True)
            self.assertEqual(ask("POST", "/api/state", {}, cookie)[0], 401, "a new key signs everybody out")
        finally:
            server._tries.clear()
            self.api("share", on=False)
        self.assertIsNone(server._remote)

    def test_queue_survives_a_restart(self):
        from studio.jobs import Queue
        q = Queue()
        q.file = config.data_dir() / "j2.json"
        q.jobs = []
        j = q.add("pack", target="klein")
        j["status"] = "running"
        q.save()
        shutil.copy(q.file, config.data_dir() / "copy.json")
        rows = json.loads((config.data_dir() / "copy.json").read_text())
        self.assertEqual(rows[0]["status"], "running")

    def test_small_things(self):
        self.assertTrue(all(comfy.frames(s) % 17 == 5 for s in (1, 4, 5, 7.5, 10)))
        self.assertGreaterEqual(comfy.frames(5), 120)
        self.assertIn(hardware.report()["level"], ("none", "light", "vulkan", "comfy", "full"))
        self.assertTrue(freevideo.status()["running"])
        self.assertEqual(media.ass_text("a{\\b1}b\\N"), "a(/b1)b/N")
        self.assertEqual(" ".join(director._pieces("One two three. " * 20)).split(), ("One two three. " * 20).split())


    @mock.patch.object(services, "PLATFORM", "windows")
    @mock.patch.object(hardware, "PLATFORM", "windows")
    def test_one_click_setup(self):
        """Install asks for the licence, queues each part once, and refuses what this computer can't run."""
        hw = {"cards": [], "gpu": {"vendor": "nvidia", "name": "RTX 4060", "vram_mb": 8188, "used_mb": 0, "load": 0, "temp": 0, "compute": 8.9, "driver": "591.44"},
              "ram_gb": 32, "disk_free_gb": 200, "level": "full", "headline": "", "notes": [], "director_model": "qwen3.5:9b"}
        ran, real = [], (hardware.report, services.install_freevideo, services.install_comfy, services.fv_installed)
        services.install_freevideo, services.install_comfy = lambda ctx: ran.append("freevideo"), lambda ctx: ran.append("comfy")
        try:
            hardware.report = lambda: {**hw, "level": "light"}
            with self.assertRaisesRegex(config.StudioError, "RTX 30"):
                self.api("install", parts=["freevideo"], license=True)
            hardware.report = lambda: hw
            with self.assertRaisesRegex(config.StudioError, "licence"):
                self.api("install", parts=["freevideo"])
            self.api("install", parts=["comfy", "freevideo"], license=True)
            end = time.time() + 15
            while len(ran) < 2 and time.time() < end:
                time.sleep(0.1)
            self.assertEqual(ran, ["freevideo", "comfy"])
            self.assertTrue(config.settings()["h3_license_ok"])
        finally:
            hardware.report, services.install_freevideo, services.install_comfy, services.fv_installed = real
            config.save_settings({"h3_license_ok": False})

    def card(self, name, gb, compute=0.0, vendor="nvidia"):
        g = {"vendor": vendor, "name": name, "vram_mb": gb * 1024, "used_mb": 0, "load": 0, "temp": 50, "compute": compute, "driver": "591.44", "id": name}
        return {**g, "tier": hardware.tier(g), "slower": 1.0, "server": "Tesla" in name}

    @mock.patch.object(hardware, "ram_gb", lambda: 32.0)
    def test_linux_and_mac_choose_what_works_there(self):
        """No FreeVideo outside Windows: NVIDIA cards use ComfyUI on Linux, AMD cards Vulkan, and Macs their own engine."""
        with mock.patch.object(hardware, "PLATFORM", "linux"), mock.patch.object(services, "PLATFORM", "linux"), mock.patch("platform.machine", lambda: "x86_64"):
            self.assertEqual([self.card(*c)["tier"] for c in (("Tesla P40", 24, 6.1), ("NVIDIA L4", 23, 8.9), ("AMD Radeon RX 9070", 16, 0.0, "amd"), ("AMD BC-250", 12, 0.0, "amd"))],
                             ["comfy", "comfy", "vulkan", "vulkan"])
            with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("Tesla P40", 24, 6.1)]):
                rows = {c["id"]: c for c in services.components()["components"]}
                self.assertEqual([k for k in ("freevideo", "comfy", "ltx", "vulkan") if rows[k]["possible"]], ["comfy", "ltx", "vulkan"])
        with mock.patch.object(hardware, "PLATFORM", "mac"), mock.patch.object(services, "PLATFORM", "mac"), mock.patch("platform.machine", lambda: "arm64"):
            with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("Apple M4", 16, 0.0, "apple")]):
                for version, possible in (("26.2", True), ("15.5", False)):
                    with mock.patch("platform.mac_ver", lambda v=version: (v, ("", "", ""), "arm64")):
                        rows = {c["id"]: c for c in services.components()["components"]}
                        self.assertEqual((rows["vulkan"]["possible"], rows["comfy"]["possible"], rows["ollama"]["possible"]), (possible, False, True))

    @mock.patch.object(services, "PLATFORM", "windows")
    @mock.patch.object(hardware, "PLATFORM", "windows")
    @mock.patch.object(hardware, "ram_gb", lambda: 32.0)
    def test_every_kind_of_card(self):
        """The right engine and the right ComfyUI build for NVIDIA, Tesla, AMD and Intel cards."""
        for g, tier, build in ((self.card("NVIDIA GeForce RTX 4060", 8, 8.9), "full", "new"), (self.card("NVIDIA L4", 23, 8.9), "full", "new"),
                               (self.card("NVIDIA A2", 15, 8.6), "full", "new"), (self.card("Tesla T4", 15, 7.5), "comfy", "new"),
                               (self.card("Tesla P4", 8, 6.1), "comfy", "old"), (self.card("Tesla M40", 12, 5.2), "vulkan", "old"),
                               (self.card("AMD Radeon RX 6600", 8, vendor="amd"), "comfy", "amd"), (self.card("AMD Radeon RX 9060 XT", 16, vendor="amd"), "comfy", "amd"),
                               (self.card("AMD Radeon RX 5700", 8, vendor="amd"), "vulkan", "old"), (self.card("Radeon RX 580 Series", 8, vendor="amd"), "vulkan", "old"), (self.card("AMD Radeon PRO W6600", 8, vendor="amd"), "comfy", "amd"),
                               (self.card("NVIDIA RTX A2000 12GB", 12, 8.6), "full", "new"), (self.card("Quadro P4000", 8, 6.1), "comfy", "old"), (self.card("AMD Radeon(TM) Graphics", 8, vendor="amd"), "light", "old"),
                               (self.card("Intel(R) Arc(TM) B580 Graphics", 12, vendor="intel"), "comfy", "intel"), (self.card("GTX 1050 Ti", 4, 6.1), "vulkan", "old"), (self.card("GeForce GT 1030", 2, 6.1), "light", "old"), (self.card("Intel(R) UHD Graphics", 6, vendor="intel"), "light", "old"),
                               (self.card("Apple M2", 10, vendor="apple"), "vulkan", "old")):
            self.assertEqual((g["tier"], services.comfy_build(g)), (tier, build), g["name"])
        real, rows = hardware.gpus, [self.card("AMD Radeon RX 9070", 16, vendor="amd"), self.card("GeForce RTX 3050", 8, 8.6), self.card("Tesla P4", 8, 6.1)]
        try:
            hardware.gpus = lambda fresh=False: rows
            self.assertEqual(hardware.pick(rows)["name"], "GeForce RTX 3050")
            self.assertEqual(hardware.card_env(), {"CUDA_VISIBLE_DEVICES": "GeForce RTX 3050"})
            config.save_settings({"gpu": "Tesla P4"})
            r = hardware.report()
            self.assertEqual((r["level"], r["gpu"]["name"]), ("comfy", "Tesla P4"))
            self.assertIn("fan", " ".join(r["notes"]))
            config.save_settings({"gpu": ""})
            rows[:] = [rows[0]]
            parts = {c["id"]: c for c in services.components()["components"]}
            self.assertTrue(parts["fasth3"]["pick"] and parts["comfy"]["possible"] and not parts["freevideo"]["possible"] and not parts["ltx"]["pick"])
        finally:
            hardware.gpus = real
            config.save_settings({"gpu": ""})

    def test_fast_clips_within_a_time_limit(self):
        """LTX-2.5 and FastH3 through ComfyUI; shots that don't fit in the time become moving pictures, talking ones last."""
        ready = services.comfy_installed, services.pack_ready, services.ensure
        services.comfy_installed, services.pack_ready, services.ensure = lambda: True, lambda k: True, lambda *a: None
        config.save_settings({"comfy_url": self.url, "video_engine": "ltx"})
        fake.SEEN["graphs"].clear()
        try:
            o = {"minutes": 0.25, "quality": "draft", "approve_script": False, "approve_images": False, "title_card": False, "export": "720p"}
            pid = self.api("create", story=STORY, options=o)["id"]
            full = {**fake.BIBLE, "scenes": [{**fake.BIBLE["scenes"][0], "shots": fake.SHOTS["shots"] + [{**fake.SHOTS["shots"][0], "lines": []}]}]}
            self.api("import_script", id=pid, text=json.dumps(full))
            talk = sum(s["seconds"] for _, s in store.shots(store.load(pid)) if s["lines"])
            server.Q.times = {"ltx-draft": [180 / (talk + 1)] * 15}         # room for the talking shots and one second more
            self.api("options", id=pid, options={"budget": 3})
            self.api("autopilot", id=pid)
            p = self.wait(pid, ["done"])
            rows = [s for _, s in store.shots(p)]
            self.assertTrue(rows[-1]["cut_for_time"] and all(s["clip_kind"] == "ai" for s in rows if s["lines"]))
            g = fake.SEEN["graphs"][0]
            self.assertIn('"They let me go today."', g["pos"]["inputs"]["text"])
            self.assertEqual((g["empty"]["inputs"]["width"], g["empty"]["inputs"]["height"], g["empty"]["inputs"]["length"] % 8), (320, 192, 1))
            self.api("options", id=pid, options={"budget": 0})
            self.assertTrue(all(s["animate"] for _, s in store.shots(store.load(pid))))
            config.save_settings({"video_engine": "fasth3"})
            self.api("make", id=pid, what="clips", targets=[rows[-1]["id"]])
            self.wait(pid, ["done"])
            self.assertIn("fasth3", fake.SEEN["graphs"][-1]["unet"]["inputs"]["unet_name"])
        finally:
            services.comfy_installed, services.pack_ready, services.ensure = ready
            config.save_settings({"comfy_url": "http://127.0.0.1:9"})
            server.Q.times = {}

    def test_vulkan_cards_make_a_film(self):
        """An RX 5700 from story to film: the Vulkan engine makes the clips and the voices are added afterwards."""
        report, ready, real = hardware.report, services.vulkan_installed, (vulkan.image, vulkan.video)
        hw = {**report(), "level": "vulkan", "gpu": self.card("AMD Radeon RX 5700", 8, vendor="amd")}
        starts = []

        def clip(ctx, prompt, picture, w, h, seconds, seed, out, **_):
            starts.append((prompt, w, h))
            out.write_bytes(fake.clip(w, h, seconds))
        try:
            hardware.report, services.vulkan_installed = lambda: hw, lambda: True
            vulkan.image, vulkan.video = lambda ctx, prompt, refs, w, h, seed, out, faces=True: out.write_bytes(fake.PNG), clip
            config.save_settings({"image_engine": "auto", "video_engine": "auto", "freevideo_url": "http://127.0.0.1:9"})
            pid = self.api("create", story=STORY, options={"minutes": 0.25, "quality": "draft", "approve_script": False, "approve_images": False, "pictures": "few", "export": "720p"})["id"]
            self.api("autopilot", id=pid)
            p = self.wait(pid, ["done"])
            rows = [s for _, s in store.shots(p)]
            self.assertTrue(all(s["mute"] and s["clip_kind"] == "ai" and s["image"] for s in rows))
            self.assertEqual(starts[0][1:], (640, 384))
            self.assertNotIn("They let me go today", starts[0][0])
            drawn = [j for j in server.Q.jobs if j["pid"] == pid and j["kind"] == "image"]
            self.assertEqual(len(drawn), len(rows) - len(store.followers(p)))
            self.assertTrue(store.followers(p))
            by_hand = self.api("create", story=STORY, options={"pictures": "few", "drawn_by": "hand"})["id"]
            self.api("import_script", id=by_hand, text=json.dumps({**fake.BIBLE, "scenes": [{**fake.BIBLE["scenes"][0], "shots": fake.SHOTS["shots"]}]}))
            skipped = store.followers(store.load(by_hand))
            self.assertTrue(skipped and not skipped & {r["id"] for r in self.api("prompts", id=by_hand)["prompts"]})
            f = self.api("project", id=pid)["forecast"]
            self.assertEqual((f["left"], f["done"]), (0, 1))
        finally:
            hardware.report, services.vulkan_installed, (vulkan.image, vulkan.video) = report, ready, real
            config.save_settings({"freevideo_url": self.url})

    def test_presentation_from_notes_to_video_and_powerpoint(self):
        """A topic becomes slides, pictures, a narrated video and a PowerPoint file that opens."""
        import re
        import xml.dom.minidom
        import zipfile
        pid = self.api("create", story="How to save money.", options={"kind": "slides", "minutes": 1, "style": "slidephoto", "theme": "gold", "presenter": "A & B", "export": "720p", "approve_images": False}, autopilot=True)["id"]
        p = self.wait(pid, ["review_script"])
        rows = [s for _, s in store.shots(p)]
        self.assertEqual([s["slide"]["layout"] for s in rows], ["cover", "points", "chart", "points", "end"])
        self.assertEqual(rows[1]["slide"]["points"], ["Start small", "Keep going"])
        self.assertEqual([b["value"] for b in rows[2]["slide"]["bars"]], [45, 30])
        self.assertFalse(p["options"]["subtitles"] or p["characters"] or any(s["animate"] for s in rows))
        self.api("edit", id=pid, kind="shot", target=rows[1]["id"], values={"slide": {"heading": "Save <first> & \"now\""}, "narration": "Start small. Keep going."})
        self.api("shot_op", id=pid, op="add", target=rows[1]["id"])
        self.api("approve", id=pid, what="script")
        p = self.wait(pid, ["done"])
        rows = [s for _, s in store.shots(p)]
        self.assertTrue(len(rows) == 6 and all(s["image"] for s in rows))
        self.assertEqual(p["films"][0]["shots"], 6)
        film = media.probe(store.media(pid, p["films"][0]["file"]))
        self.assertEqual((film["width"], film["height"]), (1280, 720))
        self.assertGreater(film["seconds"], 20)
        f = store.media(pid, self.api("powerpoint", id=pid)["file"])
        with zipfile.ZipFile(f) as z:
            names = z.namelist()
            self.assertEqual(len([n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]), 6)
            self.assertEqual(len([n for n in names if n.startswith("ppt/media/")]), 6)
            for n in names:
                if n.endswith((".xml", ".rels")):
                    xml.dom.minidom.parseString(z.read(n))
            self.assertIn("Save &lt;first&gt; &amp;", z.read("ppt/slides/slide2.xml").decode())
            self.assertIn("Start small. Keep going.", z.read("ppt/notesSlides/notesSlide2.xml").decode())
            self.assertIn("A &amp; B", z.read("ppt/slides/slide1.xml").decode())

    def test_presentation_with_words_only(self):
        """No pictures and no card needed; also from a chatbot's answer, tall, with subtitles."""
        pid = self.api("create", story="How to save money.", options={"kind": "slides", "minutes": 1, "drawn_by": "none", "aspect": "9:16", "export": "720p", "approve_script": False, "subtitles": True})["id"]
        self.assertIn("JSON Schema", self.api("handoff", id=pid)["text"])
        self.api("import_script", id=pid, text=json.dumps({**fake.PLAN, "sections": [{**fake.PLAN["sections"][0], "slides": fake.SLIDES["slides"][:3]}]}))
        self.api("autopilot", id=pid)
        p = self.wait(pid, ["done"])
        self.assertFalse(any(s["image"] for _, s in store.shots(p)) or fake.SEEN["jobs"])
        self.assertTrue(store.media(pid, p["films"][0]["srt"]).read_text(encoding="utf-8").count("-->") >= 3)
        f = self.api("workflow", id=pid)
        self.assertTrue(f)
        self.assertEqual(server.Q.forecast({**p, "stage": "film"})["parts"]["pictures"], 0)
        self.assertIn("SAVE ON A SMALL INCOME", self.api("screenplay", id=pid)["text"])

    def test_points_appear_when_they_are_said(self):
        at = slides.reveal(["Buy together", "Avoid loans"], "First of all buy food together with others. " + "Then we go on and on. " * 4 + "Avoid quick loans.", 0, 10)
        self.assertTrue(at[0] < 3 and at[1] > at[0] + 0.4, at)
        self.assertEqual([t for *_, t in slides.captions("One two three four. Five six seven eight.", 0, 4)], ["One two three four.", "Five six seven eight."])
        many = {"title": "T", "subtitle": "", "sections": [{"title": f"S{i}", "summary": f"sum{i}"} for i in range(4)]}
        self.assertEqual([[s["title"] for s in slides.make_plan(many, n)["scenes"]] for n in (0, 1, 2)], [["S0", "S1", "S2", "S3"], ["T"], ["S0", "S1"]])
        self.assertIn("sum3", slides.make_plan(many, 2)["scenes"][1]["summary"])
        for text in ("word " * 60, "Short"):
            u = slides._fit([(text, 1, 0)], 600, 400, 100)
            self.assertTrue(40 <= u <= 100)

    def test_picture_versions(self):
        """Three more to choose from; the picture in use stays until another one is taken."""
        pid = self.api("create", story=STORY, options={"drawn_by": "auto"})["id"]
        self.api("import_script", id=pid, text=json.dumps({**fake.BIBLE, "scenes": [{**fake.BIBLE["scenes"][0], "shots": fake.SHOTS["shots"]}]}))
        sid = store.load(pid)["scenes"][0]["shots"][0]["id"]
        server.Q.set_picture(pid, sid, fake.PNG)
        first = store.find_shot(store.load(pid), sid)[1]["image"]
        self.api("make", id=pid, what="more", targets=[sid])
        end = time.time() + 40
        while len(self.api("versions", id=pid, target=sid)["versions"]) < 4 and time.time() < end:
            time.sleep(0.2)
        rows = self.api("versions", id=pid, target=sid)["versions"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(store.find_shot(store.load(pid), sid)[1]["image"], first)
        other = next(r for r in rows if r != first)
        self.api("versions", id=pid, target=sid, use=other)
        self.assertEqual(store.find_shot(store.load(pid), sid)[1]["image"], other)
        with self.assertRaises(config.StudioError):
            self.api("versions", id=pid, target=sid, use="../project.json")

    @mock.patch.object(services, "PLATFORM", "windows")
    @mock.patch.object(hardware, "PLATFORM", "windows")
    @mock.patch.object(hardware, "ram_gb", lambda: 32.0)
    def test_models_page(self):
        """What suits each card, choosing by hand and back, installing one model, and doing it without internet."""
        def rows():
            return {r["id"]: r for r in self.api("models")["models"]}
        keep = {k: config.settings()[k] for k in ("image_engine", "video_engine", "director", "ollama_model", "vulkan_image_model")}
        try:
            config.save_settings({"image_engine": "auto", "video_engine": "auto"})
            for card, best in ((("RTX 4060", 8, 8.9), {"qwenimage", "h3"}), (("AMD Radeon RX 5700", 8, 0.0, "amd"), {"klein8", "fastwan"}), (("GTX 1650", 4, 7.5), {"klein", "fastwan"}), (("Old card", 2, 0.0), {"hand", "still"})):
                with mock.patch.object(hardware, "gpus", lambda fresh=False, c=card: [self.card(*c)]):
                    v = rows()
                    self.assertEqual({k for k in ("klein", "klein8", "zimage", "qwenimage", "kleincomfy", "hand", "fastwan", "ltx", "fasth3", "h3", "still") if v[k]["best"]}, best, card)
                    self.assertEqual(sum(r["best"] for r in v.values() if r["job"] == "write"), 1)
            with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("GTX 1650", 4, 7.5)]):
                self.assertIn("6 GB", rows()["klein8"]["why"])
                with self.assertRaisesRegex(config.StudioError, "6 GB"):
                    self.api("model_get", model="klein8")
            with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("AMD Radeon RX 5700", 8, 0.0, "amd")]):
                got = []
                with mock.patch.object(services, "install_vulkan", lambda ctx: got.append("engine")), mock.patch.object(models, "fetch", lambda url, target, *a, **k: got.append(target.name)), \
                        mock.patch.object(services, "choose_disk", lambda gb: got.append(round(gb))), mock.patch.object(services, "_need", lambda *a: None):
                    self.api("model_get", model="zimage")
                    end = time.time() + 10
                    while len(got) < 4 and time.time() < end:
                        time.sleep(0.1)
                self.assertEqual(got[1:], ["engine", "z_image_turbo-Q4_K.gguf", "ae.safetensors"])
            v = self.api("model_use", model="write:qwen4:35b-a3b")
            self.assertTrue(next(r for r in v["models"] if r["id"] == "write:qwen4:35b-a3b")["using"] and not v["auto"]["write"])
            self.assertTrue(self.api("model_use", model="auto:write")["auto"]["write"])
            self.api("model_use", model="still")
            self.assertEqual(config.settings()["video_engine"], "motion")
            with self.assertRaisesRegex(config.StudioError, "Install"):
                self.api("model_use", model="zimage")
            for mid in rows():
                self.assertTrue(self.api("model_hand", model=mid)["steps"])
            self.assertEqual([f["name"] for f in self.api("model_hand", model="zimage")["files"]], ["z_image_turbo-Q4_K.gguf", "ae.safetensors"])
        finally:
            config.save_settings(keep)

    def test_finest_picture_model_is_used(self):
        size = [8]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(vulkan, "model", lambda n: services.Path(d) / n), mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("RX 5700", size[0], 0.0, "amd")]):
            self.assertEqual(vulkan.picture_model(), "klein")
            for n in ("z_image_turbo-Q4_K.gguf", "ae.safetensors"):
                (services.Path(d) / n).touch()
            self.assertEqual((vulkan.picture_model(), vulkan.picture_model(faces=False)), ("klein", "zimage"))
            (services.Path(d) / "flux-2-klein-4b-Q8_0.gguf").touch()
            self.assertEqual(vulkan.picture_model(), "klein8")
            size[0] = 4
            self.assertEqual((vulkan.picture_model(), vulkan.picture_model(faces=False)), ("klein", "klein"))

    @mock.patch.object(services, "PLATFORM", "windows")
    @mock.patch.object(hardware, "PLATFORM", "windows")
    @mock.patch.object(hardware, "ram_gb", lambda: 32.0)
    def test_disk_that_cannot_hold_big_files(self):
        """FAT32 stops at 4 GB per file: say so before the download, not after 4 GB of it."""
        class Big:
            status, headers = 200, {"Content-Length": str(4300629440)}
            __enter__, __exit__ = lambda s: s, lambda s, *a: False
            read = lambda s, n: self.fail("nothing may be downloaded")      # noqa: E731
        with tempfile.TemporaryDirectory() as d, mock.patch.object(models, "fat32", lambda p: True), mock.patch("urllib.request.urlopen", lambda *a, **k: Big()):
            with self.assertRaisesRegex(config.StudioError, "FAT32"):
                models.fetch("https://example.com/x", services.Path(d) / "x.gguf", lambda *a: None, lambda: False)
        with mock.patch.object(services, "fat32", lambda p: True), mock.patch.object(catalog, "fat32", lambda p: True), mock.patch.object(services, "comfy_installed", lambda: False):
            with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("RTX 4060", 8, 8.9)]):
                rows = {c["id"]: c for c in services.components()["components"]}
                self.assertEqual([k for k in ("freevideo", "comfy", "ltx", "fasth3", "vulkan") if "FAT32" in rows[k]["why"]], ["freevideo", "comfy", "ltx", "fasth3"])
                v = {r["id"]: r for r in self.api("models")["models"]}
                self.assertTrue("FAT32" in v["klein8"]["why"] and not v["zimage"]["why"])
        self.assertFalse(config.fat32(config.BASE) and os.name != "nt")

    def test_picture_gets_smaller_when_the_card_is_full(self):
        tried = []

        def run(args, out, ctx, steps, tile=None):
            tried.append((args[args.index("-W") + 1], args[args.index("-H") + 1]))
            if tried[-1][0] > 832:
                raise vulkan.NoRoom("full")
            out.write_bytes(fake.PNG)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(vulkan, "_run", run), mock.patch.object(vulkan, "root", lambda: services.Path(d)), mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("RX 5700", 8, 0.0, "amd")]):
            with self.assertRaisesRegex(config.StudioError, "Install it in Models"):
                vulkan.image(None, "x", [], 1024, 576, 1, services.Path(d) / "a.png")
            (services.Path(d) / "models").mkdir()
            vulkan.model("flux-2-klein-4b-Q4_0.gguf").touch()
            vulkan.image(None, "x", [], *vulkan.picture_size("16:9", "balanced"), 1, services.Path(d) / "a.png")
            self.assertEqual(tried, [(1024, 576), (1024, 576), (832, 480)])
            self.assertEqual((vulkan.picture_size("9:16", "balanced"), vulkan.picture_size("16:9", "quality"), vulkan.picture_size("16:9", "draft")), ((576, 1024), (1280, 704), (832, 480)))
        with mock.patch.object(hardware, "gpus", lambda fresh=False: [self.card("GTX 1650", 4, 7.5)]):
            self.assertEqual(vulkan.picture_size("16:9", "balanced"), (832, 480))

    def test_the_disk_with_room_is_chosen(self):
        """Built-in disks come first, a USB disk only when nothing else fits, and nothing moves once engines are there."""
        moved = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(services, "engines_dir", lambda: services.Path(d)), mock.patch.object(services, "move_to_drive", moved.append), \
                mock.patch.object(services, "_free_gb", lambda p: 8), mock.patch.object(services, "lost", lambda: ""):
            usb, inside, small = {"drive": "D:", "free_gb": 700, "usb": True, "fat32": False}, {"drive": "E:", "free_gb": 100, "usb": False, "fat32": False}, {"drive": "C:", "free_gb": 8, "usb": False, "fat32": False}
            with mock.patch.object(services, "_drives", lambda: [small, usb, inside]):
                self.assertEqual(services.choose_disk(20), "E:")
                self.assertEqual(services.choose_disk(200), "D:")
                inside["fat32"] = True
                self.assertEqual(services.choose_disk(20), "D:", "a disk that can't hold big files comes last")
                self.assertEqual(services.choose_disk(2), "")
                self.assertEqual(services.choose_disk(2000), "")
                (services.Path(d) / "Vulkan").mkdir()
                self.assertEqual(services.choose_disk(20), "")
            self.assertEqual(moved, ["E:", "D:", "D:"])
        if os.name == "nt":
            keep = config.settings()["engines_dir"]
            free = next(c for c in "QRSTUVWXYZ" if not os.path.exists(c + ":/"))
            try:
                config.save_settings({"engines_dir": f"{free}:\\Engines"})
                self.assertEqual(services.lost(), free + ":")
                self.assertEqual(self.api("setup")["setup"]["lost"], free + ":")
                with self.assertRaisesRegex(config.StudioError, "Plug it in"):
                    services.choose_disk(1)
            finally:
                config.save_settings({"engines_dir": keep})

    def test_workflow_page(self):
        config.save_settings({"director": "ollama"})
        pid = self.api("create", story=STORY)["id"]
        v = self.api("workflow", id=pid)
        rows = {r["id"]: r for r in v["steps"]}
        self.assertEqual({x for link in v["links"] for x in link}, set(rows), "every step is connected to something")
        self.assertTrue(rows["pictures"]["ok"] and rows["clips"]["ok"], rows)
        self.assertEqual((rows["clips"]["by"], rows["pictures"]["done"]), ("FreeVideo", 0))
        self.assertFalse(any(self.api("workflow", check=True)["checked"].values()))
        config.save_settings({"video_engine": "fasth3"})
        self.assertIn("isn't ready", next(r for r in self.api("workflow")["steps"] if r["id"] == "clips")["why"])
        with mock.patch.object(services, "auto_parts", lambda ok: []):
            self.assertIn("Clips", self.api("connect")["fixed"][0])
        self.assertEqual(config.settings()["video_engine"], "auto")

    def test_own_comfy_workflows_are_wired(self):
        n = comfy.node
        g = {"1": n("CheckpointLoaderSimple", ckpt_name="x.safetensors"), "2": n("CLIPTextEncode", clip=["1", 1], text="ugly"), "3": n("CLIPTextEncode", clip=["1", 1], text="a cat"),
             "4": n("EmptyLatentImage", width=512, height=512, batch_size=1), "5": n("KSampler", model=["1", 0], negative=["2", 0], positive=["3", 0], latent_image=["4", 0], seed=5, steps=20),
             "6": n("VAEDecode", samples=["5", 0], vae=["1", 2]), "7": n("SaveImage", images=["6", 0], filename_prefix="x")}
        w, found = workflow.wire(g, False)
        self.assertEqual((w["3"]["inputs"]["text"], w["2"]["inputs"]["text"], w["5"]["inputs"]["seed"], w["4"]["inputs"]["width"]), ("%PROMPT%", "ugly", "%SEED%", "%WIDTH%"))
        self.assertEqual(g["3"]["inputs"]["text"], "a cat", "the original isn't touched")
        with self.assertRaisesRegex(config.StudioError, "Load Image"):
            workflow.wire(g, True)
        with self.assertRaisesRegex(config.StudioError, r"Export \(API\)"):
            workflow.wire({"nodes": [], "links": []}, False)
        for kind in ("ltx", "h3", "fasth3"):        # the app's own, with its marks taken out, must come back wired
            own = json.loads(json.dumps(comfy.sample(kind)).replace("%PROMPT%", "words").replace("%IMAGE%", "a.png"))
            w, _ = workflow.wire(own, True)
            self.assertIn("%PROMPT%", json.dumps(w["cond"] if kind != "ltx" else w["pos"]))
            self.assertEqual(w["img"]["inputs"]["image"], "%IMAGE%")
        try:
            r = config.http(self.base + "api/upload?kind=workflow&target=image&name=a.json", json.dumps(g).encode(), {"X-Studio": "1"})
            self.assertEqual(r["found"], ["prompt", "size", "a new seed each time"])
            v = comfy.custom(config.settings()["comfy_image_workflow"], {"PROMPT": "hello", "WIDTH": 8, "HEIGHT": 16, "SEED": 3})
            self.assertEqual((v["3"]["inputs"]["text"], v["4"]["inputs"]["width"], v["5"]["inputs"]["seed"]), ("hello", 8, 3))
            self.assertTrue(self.api("workflow")["own"]["image"])
        finally:
            self.api("workflow_drop", kind="image")
        self.assertFalse(self.api("workflow")["own"]["image"])

    def test_queue_buttons(self):
        q = server.Q
        self.api("queue", op="pause")
        try:
            a, b = (q.add("video", "", x, x) for x in ("one", "two"))
            time.sleep(0.3)
            self.assertEqual((a["status"], self.api("state")["paused"]), ("queued", True))
            self.api("queue", op="first", job=b["id"])
            with q.lock:
                self.assertIs(q._next("setup"), None)
                config.save_settings({"paused": False})
                self.assertIs(q._next("gpu"), b)
                config.save_settings({"paused": True})
            q.cancel(a["id"])
            q.cancel(b["id"])
            self.api("queue", op="retry", job=a["id"])
            self.assertEqual(a["status"], "queued")
            q.cancel(a["id"])
            self.api("queue", op="clear")
            self.assertFalse([j for j in q.jobs if j["status"] not in ("queued", "running")])
        finally:
            self.api("queue", op="resume")

    def test_documents_and_speech(self):
        import io
        import zipfile
        f = io.BytesIO()
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:p><w:t>Mama &amp; the</w:t><w:t> goat</w:t></w:p><w:p><w:t>The end.</w:t></w:p></w:document>")
        up = lambda name, data: config.http(self.base + "api/upload?kind=document&name=" + name, data, {"X-Studio": "1"})["document"]
        self.assertEqual(up("My_story.docx", f.getvalue()), {"title": "My story", "text": "Mama & the goat\nThe end.", "cut": False})
        self.assertEqual(up("a.txt", "Ọba waves".encode("utf-16"))["text"], "Ọba waves")
        with self.assertRaises(config.StudioError):
            up("a.docx", b"not a zip")
        r = self.api("speak", text="Good morning, my people.", voice="bf_emma", speed=1.1)["speech"]
        self.assertTrue(config.http(f"{self.base}speech/{r['file']}", raw=True).startswith(b"RIFF"))
        self.assertEqual(self.api("speeches")["speeches"][0]["id"], r["id"])
        self.assertEqual(self.api("speeches", drop=r["id"])["speeches"], [])
        with self.assertRaises(config.StudioError):
            self.api("speak", text="x" * 5000)

    def test_examples_open_as_projects(self):
        rows = self.api("samples")["samples"]
        self.assertTrue(rows)
        for x in rows:
            self.assertTrue(config.http(self.base + x["film"], raw=True)[4:8] == b"ftyp")
            pid = self.api("sample_open", sample=x["id"])["id"]
            p = self.api("project", id=pid)["project"]
            self.assertEqual(p["stage"], "done")
            for _, s in store.shots(p):
                store.media(pid, s["image"]), store.media(pid, s["clip"])
            store.media(pid, p["films"][0]["file"])
        with self.assertRaises(config.StudioError):
            self.api("sample_open", sample="../x")

    def test_update_button(self):
        import hashlib
        import io
        import tarfile
        from pathlib import Path
        good = "sha256:" + "a" * 64
        def release(v, digest=good, host=update.PAGE):
            return {"tag_name": "v" + v, "body": "News", "assets": [{"browser_download_url": f"{host}/download/v{v}/Adatech-AI-Gen-{v}-{n}", "digest": digest, "size": 9} for n in update.FILE.values()]}
        self.assertEqual(len(update.read(release("9.0.0"))["files"]), 5)
        self.assertFalse(update.read(release("9.0.0", ""))["files"], "no checksum, no update")
        self.assertFalse(update.read(release("9.0.0", host="https://example.com"))["files"], "only this app's own releases")
        self.assertTrue(update.numbers("1.10.0") > update.numbers("1.9.3"))
        root = Path(DATA) / "upd"
        here, tar = root / "Adatech-AI-Gen", io.BytesIO()
        (here / "studio").mkdir(parents=True)
        (here / "old.txt").write_text("old")
        with tarfile.open(fileobj=tar, mode="w:gz") as t:
            for n, b in (("app.py", b"new"), ("start.sh", b"#!/bin/sh"), ("studio/__init__.py", b'__version__ = "9.0.0"')):
                i = tarfile.TarInfo("Adatech-AI-Gen/" + n)
                i.size, i.mode = len(b), 0o755
                t.addfile(i, io.BytesIO(b))
        sums, closed = "sha256:" + hashlib.sha256(tar.getvalue()).hexdigest(), []
        def give(url, target, progress, cancelled, name, sha256):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.getvalue())
            self.assertEqual("sha256:" + sha256, sums)
            return target
        with mock.patch.object(update, "BASE", here), mock.patch.object(update, "kind", lambda: "linux"), mock.patch.object(update, "fetch", give), \
                mock.patch.object(update, "http", lambda *a, **k: release("9.0.0", sums)), mock.patch.object(server, "close", lambda: closed.append(1)):
            self.assertTrue(self.api("update", check=True)["update"]["can"])
            self.assertTrue(self.api("state")["update"]["newer"])
            self.api("update_install")
            for _ in range(100):
                if closed or update.STATE["error"]:
                    break
                time.sleep(0.1)
            self.assertEqual((closed, update.STATE["error"]), ([1], ""))
            self.assertEqual(((here / "app.py").read_text(), (here / "old.txt").exists()), ("new", False))
            self.assertEqual(update._after, ("start", here / "start.sh"))
            update._after = None
            update.STATE.update(phase="", progress=0, note="")
            with mock.patch.object(update, "http", lambda *a, **k: release("1.0.0")):
                self.assertFalse(self.api("update", check=True)["update"]["newer"])
            with self.assertRaises(config.StudioError):
                self.api("update_install")
        if os.name == "nt":
            ran = []
            shutil.rmtree(config.data_dir() / "logs", ignore_errors=True)
            with mock.patch.object(update, "_after", ("setup", root / "setup.exe")), mock.patch.object(update.subprocess, "Popen", lambda cmd, **k: ran.append(cmd)):
                update.finish()
            log = next(x for x in ran[0] if x.startswith("/LOG="))[5:]
            self.assertTrue(Path(log).parent.is_dir(), "the installer can't make the folder for its log")
            self.assertIn(f"/WAITPID={os.getpid()}", ran[0])
        evil = root / "evil.zip"
        import zipfile
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../../out.txt", "x")
        with self.assertRaises(config.StudioError):
            update.unpack(evil, root / "e", "9.0.0")
        (Path(DATA) / "update.json").unlink()

    def test_firewall_asks_windows(self):
        if os.name != "nt":
            with self.assertRaises(config.StudioError):
                server.open_firewall()
            return
        import ctypes
        seen = []
        shell = mock.Mock()
        shell.ShellExecuteW = lambda *a: seen.append(a) or 42
        with mock.patch.object(ctypes, "windll", mock.Mock(shell32=shell)):
            self.api("firewall")
            self.assertEqual(seen[0][1], "runas")
            self.assertIn("remoteip=localsubnet", seen[0][3])
            shell.ShellExecuteW = lambda *a: 5
            with self.assertRaisesRegex(config.StudioError, "wasn't allowed"):
                self.api("firewall")

    def test_vulkan_engine_talks_to_the_right_card(self):
        listing = "Vulkan0\tIntel(R) HD Graphics 630\nVulkan1\tNVIDIA GeForce GTX 1050 Ti\nCPU\tIntel(R) Core(TM)\n"
        self.assertEqual(vulkan.device(listing, "NVIDIA GeForce GTX 1050 Ti"), "Vulkan1")
        self.assertEqual(vulkan.device("Vulkan0\tAMD Radeon Graphics (RADV GFX1013)\n", "AMD BC-250"), "Vulkan0")
        self.assertEqual(vulkan.device("Vulkan0\tAMD Radeon RX 5700\nVulkan1\tAMD Radeon(TM) Graphics\n", "AMD Radeon RX 5700"), "Vulkan0")
        with self.assertRaises(config.StudioError):
            vulkan.device("CPU\tIntel", "AMD Radeon RX 5700")
        log = "loading\n  |==| 298/298 - 429.16MB/s\n[I] sampling started: method=euler\n"
        self.assertEqual(vulkan.follow("loading", 4), (None, "Loading the model"))
        self.assertEqual(vulkan.follow(log, 4), (None, "Step 1 of 4"))
        log += "\r  |==>  | 2/4 -   6.29s/it - ETA 00:24\x1b[K"
        self.assertEqual(vulkan.follow(log, 4), (0.475, "Step 3 of 4"))
        self.assertEqual(vulkan.follow(log + "\n[I] sample completed in 37.40 s\n | 4/8 - 1.7it/s", 4), (0.85 + 0.12 * 4 / 8, "Finishing the frames"))
        self.assertTrue(all(vulkan.frames(s) % 4 == 1 for s in (1, 3.3, 5, 7)) and vulkan.frames(60) == 121)

    def test_progress_and_time_left(self):
        """What the engine says wins; then its speed so far; then how long such jobs take. A bar never claims to be done early."""
        pace, now = server.Q.pace, time.time()
        j = {"status": "running", "lane": "gpu", "progress": 0, "started": now - 30, "expect": 60}
        self.assertEqual(pace(j, now), (0.5, 30))
        self.assertEqual(pace({**j, "started": now - 600}, now)[0], 0.9)
        self.assertEqual(pace({**j, "progress": 0.6, "seen": now, "started": now - 60}, now), (0.6, 40))
        self.assertEqual(pace({**j, "progress": 0.6, "left": 50, "seen": now - 10}, now), (0.6, 40))
        self.assertEqual(pace({**j, "status": "queued"}, now), (0, 60))
        self.assertEqual(pace({**j, "lane": "setup", "progress": 0.2, "expect": 0}, now), (0.2, None))
        graph = {"1": {"class_type": "CLIPTextEncode"}, "2": {"class_type": "SamplerCustomAdvanced"}, "3": {"class_type": "VAEDecodeTiled"}}
        kept = config.settings()["comfy_url"]
        config.save_settings({"comfy_url": self.url})
        try:
            fake.SEEN["bye"].clear()
            comfy.listen()
            end = time.time() + 5
            while "far" not in comfy.LIVE and time.time() < end:
                time.sleep(0.05)
        finally:
            fake.SEEN["bye"].set()
            config.save_settings({"comfy_url": kept})
        f, words = comfy.far(graph, comfy.LIVE["far"])
        self.assertAlmostEqual(f, (5 + 30) / 79)
        self.assertEqual(words, "Step 5 of 8")
        self.assertEqual(fake.SEEN["pong"][0], 0x8A)

    def test_story_page(self):
        """A title and a few words become a story; storybooks come in with their writer's name; both can be changed and removed."""
        self.api("story_write", title="", rough="A son finds his name in his mother's red book", size="short")
        end = time.time() + 20
        while (rows := self.api("stories")["stories"])[0]["from"] != "written" and time.time() < end:
            time.sleep(0.2)
        self.assertEqual(rows[0]["title"], "The Red Book")
        with self.assertRaises(config.HttpError):
            self.api("story_write", title="", rough=" ")
        page = "# The Drum\n\n##\n" + "\n\n##\n".join(["Ama hears a drum by the river at night. " * 5] * 5) + "\n\n##\n* License: [CC-BY]\n* Text: Ama Writer\n* Language: en\n"
        self.assertIsNone(finder.book("x.md", page.replace("CC-BY", "CC-BY-NC")))
        real = finder.http
        try:
            finder.http = lambda url, timeout=0, raw=False: page.encode() if raw else [{"name": f"{i}.md", "size": 2000} for i in range(3)]
            self.assertEqual(self.api("stories_pull")["added"], 3)
            with self.assertRaises(config.HttpError):
                self.api("stories_pull")
        finally:
            finder.http = real
        s = self.api("stories")["stories"][0]
        self.assertIn("Ama Writer", s["credit"])
        self.assertNotIn("License", s["text"])
        self.api("story_save", story={**s, "title": "New name"})
        self.assertEqual(self.api("stories")["stories"][0]["title"], "New name")
        for x in (s["id"], "s-twin"):
            self.api("story_delete", story=x)
        self.assertFalse({s["id"], "s-twin"} & {x["id"] for x in self.api("stories")["stories"]})

    def test_hot_card_rests(self):
        config.save_settings({"cool_down": True})
        temps, real, sleep = [90, 80, 60], hardware.gpus, time.sleep
        hardware.gpus = lambda fresh=False: [{**self.card("Tesla P4", 8, 6.1), "temp": temps.pop(0) if len(temps) > 1 else temps[0]}]
        notes = []
        try:
            time.sleep = lambda s: sleep(1.05 if s == 3 else s)
            server.Q._cool(type("C", (), {"cancelled": lambda s: False, "progress": lambda s, f, t="": notes.append(t)})())
        finally:
            hardware.gpus, time.sleep = real, sleep
        self.assertEqual(len(notes), 2)

    def test_find_a_story(self):
        self.api("ideas", words="a family shop")
        end = time.time() + 20
        while (v := self.api("ideas"))["words"] != "a family shop" and time.time() < end:
            time.sleep(0.2)
        self.assertEqual(len(v["ideas"]), 5)
        real, seen = finder.http, []
        try:
            finder.http = lambda url, timeout=0: seen.append(url) or {"query": {"search": [{"pageid": 7, "title": "Moremi", "snippet": "a <b>queen</b> &amp; heroine"}]}}
            r = self.api("find", site="wikipedia", words="queen")["rows"][0]
            self.assertEqual((r["text"], r["url"]), ("a queen & heroine…", "https://en.wikipedia.org/wiki/Moremi"))
        finally:
            finder.http = real
        with self.assertRaises(config.HttpError):
            self.api("find", site="http://evil.example", words="x")

    def test_download_key_stays_with_hugging_face(self):
        """The key goes to the first address only, not to the file server it points to."""
        import http.server
        import threading
        seen = []

        class R(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                self.send_response(302 if self.path == "/a" else 200)
                self.send_header("Location", "/b") if self.path == "/a" else self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"" if self.path == "/a" else b"ok")
        s = http.server.HTTPServer(("127.0.0.1", 0), R)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        models.fetch(f"http://127.0.0.1:{s.server_address[1]}/a", config.data_dir() / "k.bin", key="hf_x")
        s.shutdown()
        self.assertEqual(seen, [("/a", "Bearer hf_x"), ("/b", None)])

    def test_setup_progress_is_readable(self):
        seen, ctx = [], type("C", (), {"progress": lambda s, f, t="": seen.append((f, t))})()
        phase = [0, 1]
        services._show({"event": "freevideo_ui", "kind": "phase", "label": "Download models", "done": 2, "total": 4}, phase, ctx)
        services._show({"event": "freevideo_ui", "kind": "progress", "label": "Video model", "done": 2**33, "total": 2**34, "unit": "bytes",
                        "remaining_seconds": 600}, phase, ctx)
        self.assertEqual(seen[1][1], "Video model: 8.0 of 16.0 GB, about 10 min left")
        self.assertTrue(seen[0][0] < seen[1][0] < 0.75)


if __name__ == "__main__":
    unittest.main()
