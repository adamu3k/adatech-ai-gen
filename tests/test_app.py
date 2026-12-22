"""End-to-end checks with pretend engines.  python -m unittest tests.test_app"""
import json
import os
import shutil
import tempfile
import time
import unittest

DATA = tempfile.mkdtemp(prefix="aims-test-")
os.environ["ADATECH_DATA"] = DATA

from studio import config, director, hardware, llm, media, server, services, store, voice      # noqa: E402
from studio.engines import comfy, freevideo                                          # noqa: E402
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
        config.save_settings({"image_engine": "freevideo", "video_engine": "freevideo"})

    def api(self, name, **b):
        return config.http(self.base + "api/" + name, b, {"X-Studio": "1"}, timeout=60)

    def wait(self, pid, stages, secs=100):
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
        self.assertIn(hardware.report()["level"], ("none", "light", "full"))
        self.assertTrue(freevideo.status()["running"])
        self.assertEqual(media.ass_text("a{\\b1}b\\N"), "a(/b1)b/N")
        self.assertEqual(" ".join(director._pieces("One two three. " * 20)).split(), ("One two three. " * 20).split())


    def test_one_click_setup(self):
        """Install asks for the licence, queues each part once, and refuses what this computer can't run."""
        hw = {"gpu": {"name": "RTX 4060", "vram_mb": 8188, "used_mb": 0, "load": 0, "temp": 0, "compute": 8.9, "driver": "591.44"},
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
