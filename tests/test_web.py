"""The show picker's server and the player's rules (python -m unittest). mpv itself isn't run."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from backseat.config import Config
from backseat.player import Progress, Settings, dvd_args, mpv_args
from backseat.sync import Library
from backseat.web import App, serve

MOVIE = "a" * 32
EP1, EP2, EP3 = "b" * 32, "c" * 32, "d" * 32


class FakePlayer:
    def __init__(self):
        self.calls = []

    def play(self, files, start, title, info=None):
        self.info = info
        self.calls.append(("play", [f.name for f in files], start, title))

    def play_dvd(self):
        self.calls.append(("dvd",))

    def stop(self):
        self.calls.append(("stop",))

    def set_audio_delay(self, ms):
        self.calls.append(("delay", ms))

    def set_show_gain(self, db):
        self.calls.append(("gain", db))

    def set_dim(self, dim, level):
        self.calls.append(("dim", dim, level))

    def status(self):
        return {"playing": False, "title": None}


class PickerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name) / "media"
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=media)
        lib = Library(media)
        entries = {}
        for item_id, extra in [
            (MOVIE, {"title": "Moon Camp", "kind": "movie", "durationSeconds": 5040}),
            (EP2, {"title": "Moon Pancakes", "kind": "episode", "seriesId": "s-1", "seriesName": "Rocket Pups", "season": 1, "episode": 2, "durationSeconds": 660}),
            (EP1, {"title": "Blast Off!", "kind": "episode", "seriesId": "s-1", "seriesName": "Rocket Pups", "season": 1, "episode": 1, "durationSeconds": 660}),
            (EP3, {"title": "The Comet Chase", "kind": "episode", "seriesId": "s-1", "seriesName": "Rocket Pups", "season": 1, "episode": 3, "durationSeconds": 660}),
        ]:
            lib.video(item_id).write_bytes(b"video")
            entries[item_id] = {"itemId": item_id, "sizeBytes": 5, "sha256": "x", "kids": ["k"], **extra}
        lib.poster(EP1).write_bytes(b"\xff\xd8poster")
        lib.save(entries)
        self.player = FakePlayer()
        self.dvd_in = False
        self.app = App(self.cfg, player=self.player, dvd=lambda _dev: self.dvd_in)
        self.httpd = serve(self.app, 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as r:
            return r.status, r.read()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_library_groups_episodes_under_their_show_in_order(self):
        _, body = self.get("/api/library")
        lib = json.loads(body)
        self.assertEqual([m["title"] for m in lib["movies"]], ["Moon Camp"])
        show = lib["shows"][0]
        self.assertEqual(show["name"], "Rocket Pups")
        self.assertEqual([e["episode"] for e in show["episodes"]], [1, 2, 3])
        self.assertEqual(show["next"], EP1)
        self.assertEqual(show["poster"], f"/posters/{EP1}.jpg")
        self.assertFalse(lib["dvd"])

    def test_next_episode_follows_the_last_one_watched(self):
        self.app.progress.save(EP1, 660, 660)  # watched
        show = self.app.library()["shows"][0]
        self.assertEqual(show["next"], EP2)
        self.assertTrue(show["episodes"][0]["watched"])

    def test_half_watched_shows_come_up_as_keep_watching(self):
        self.app.progress.save(MOVIE, 1800, 5040)
        lib = self.app.library()
        self.assertEqual(lib["keepWatching"][0], {"kind": "movie", "id": MOVIE, "at": lib["keepWatching"][0]["at"]})
        self.assertAlmostEqual(lib["movies"][0]["progress"], 1800 / 5040, places=2)

    def test_playing_an_episode_plays_the_rest_of_the_show_after_it(self):
        status, body = self.post("/api/play", {"id": EP2})
        self.assertEqual(status, 200)
        self.assertEqual(self.player.calls[-1], ("play", [f"{EP2}.mp4", f"{EP3}.mp4"], 0.0, "Rocket Pups"))
        # The controls show the show's name and each episode's number and name.
        self.assertEqual(self.player.info, [
            {"title": "Rocket Pups", "subtitle": "Episode 2 · Moon Pancakes"},
            {"title": "Rocket Pups", "subtitle": "Episode 3 · The Comet Chase"},
        ])

    def test_episode_names_drop_the_series_and_number_reelforge_puts_in_front(self):
        from backseat.web import episode_name
        e = {"seriesName": "Phineas and Ferb", "kind": "episode", "episode": 1}
        self.assertEqual(episode_name({**e, "title": "Phineas and Ferb S05E01 · Summer Block Buster"}), "Summer Block Buster")
        self.assertEqual(episode_name({**e, "title": "Phineas and Ferb S05E01"}), "")
        self.assertEqual(episode_name({**e, "title": "Summer Block Buster"}), "Summer Block Buster")
        self.assertEqual(self.app.now_info({**e, "title": "Phineas and Ferb S05E01"}), {"title": "Phineas and Ferb", "subtitle": "Episode 1"})
        self.assertEqual(self.app.now_info({"kind": "movie", "title": "Moon Camp"}), {"title": "Moon Camp", "subtitle": ""})

    def test_the_player_tells_the_controls_what_each_file_is(self):
        from backseat.player import Player, Progress, Settings, now_path
        launched = []
        p = Player(self.cfg, Settings(Path(self.tmp.name) / "s.json"), Progress(Path(self.tmp.name) / "p.json"), Path(self.tmp.name), launch=lambda a: launched.append(a) or None)
        p.play([Path("/m/a.mp4"), Path("/m/b.mp4")], 0, "Rocket Pups", [{"title": "Rocket Pups", "subtitle": "Episode 1 · Blast Off!"}, {"title": "Rocket Pups", "subtitle": "Episode 2 · Moon Pancakes"}])
        now = json.loads(now_path(p.sock).read_text(encoding="utf-8"))
        self.assertEqual(now["items"][1], {"path": "/m/b.mp4", "title": "Rocket Pups", "subtitle": "Episode 2 · Moon Pancakes"})
        self.assertIn(f"--script-opts=backseat-now={now_path(p.sock)}", launched[0])

    def test_resumes_a_few_seconds_before_where_they_stopped(self):
        self.app.progress.save(MOVIE, 1800, 5040)
        status, body = self.post("/api/play", {"id": MOVIE})
        self.assertTrue(body["resumed"])
        self.assertEqual(self.player.calls[-1][2], 1795)

    def test_a_show_no_longer_on_the_player_says_so(self):
        status, body = self.post("/api/play", {"id": "e" * 32})
        self.assertEqual(status, 404)
        self.assertIn("isn't on the player", body["error"])
        self.assertEqual(self.post("/api/play", {"id": "../etc"})[0], 400)

    def test_dvd_plays_only_with_a_disc_in(self):
        self.assertEqual(self.post("/api/play-dvd", {})[0], 409)
        self.dvd_in = True
        self.assertEqual(self.post("/api/play-dvd", {})[0], 200)
        self.assertEqual(self.player.calls[-1], ("dvd",))

    def test_grown_up_settings_are_kept_within_limits_and_applied(self):
        status, s = self.post("/api/admin/settings", {"audioDelayMs": -5000, "maxVolume": 300})
        self.assertEqual({k: s[k] for k in ("audioDelayMs", "maxVolume", "turns")}, {"audioDelayMs": -1000, "maxVolume": 100, "turns": True})
        self.assertEqual(self.player.calls[-1], ("delay", -1000))
        _, body = self.get("/api/admin")
        a = json.loads(body)
        self.assertEqual(a["shows"], 4)
        self.assertIsNone(a["lastSync"])

    def test_serves_the_picker_and_posters_but_nothing_outside_ui(self):
        status, html = self.get("/")
        self.assertIn(b"Back Seat Cinema", html)
        self.assertEqual(self.get(f"/posters/{EP1}.jpg")[1], b"\xff\xd8poster")
        for bad in ("/ui/../config.py", "/ui/%2e%2e/web.py", "/posters/../library.json"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get(bad)
            self.assertEqual(e.exception.code, 404)


class PlayerRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_mpv_command(self):
        a = mpv_args([Path("/m/a.mp4"), Path("/m/b.mp4")], 95.0, {"audioDelayMs": -180, "maxVolume": 70}, self.cfg, Path("/run/s.sock"), "Rocket Pups")
        self.assertIn("--fs", a)
        self.assertIn("--audio-delay=-0.180", a)
        self.assertIn("--audio-device=pipewire/backseat_headphones", a)
        self.assertIn("--start=95.0", a)
        self.assertIn("--reset-on-next-file=start", a)  # only the first episode resumes
        self.assertEqual(a[-3:], ["--", "/m/a.mp4", "/m/b.mp4"])
        # The CPU decodes: the Pi 5's HEVC hardware gave a blue screen with sound under the kiosk.
        self.assertIn("--hwdec=no", a)
        self.assertIn("--sid=no", a)  # never subtitles
        self.assertIn("--log-file=/run/backseat-mpv.log", a)

    def test_old_hwdec_default_now_means_the_cpu(self):
        from backseat.config import load
        conf = self.dir / "b.toml"
        for written, used in (('"auto-safe"', "no"), ('""', "no"), ('"drm"', "drm")):
            conf.write_text(f'[reelforge]\nurl = "http://x"\napi_key = "k"\n[playback]\nhwdec = {written}\n', encoding="utf-8")
            self.assertEqual(load(conf).hwdec, used)
        conf.write_text('[reelforge]\nurl = "http://x"\napi_key = "k"\n', encoding="utf-8")
        self.assertEqual(load(conf).hwdec, "no")

    def test_dvd_command(self):
        a = dvd_args({"audioDelayMs": 0, "maxVolume": 70}, self.cfg, Path("/run/s.sock"))
        self.assertEqual(a[-2:], ["--dvd-device=/dev/sr0", "dvd://"])
        self.assertIn("--sid=no", a)  # a DVD's subtitles stay off too
        self.assertNotIn("--", a)

    def test_resume_rules(self):
        p = Progress(self.dir / "progress.json")
        p.save("x", 20, 600)
        self.assertEqual(p.resume_at("x"), 0)  # under 30 s: start over
        p.save("x", 300, 600)
        self.assertEqual(p.resume_at("x"), 295)
        p.save("x", 590, 600)
        self.assertEqual(p.resume_at("x"), 0)  # in the credits: watched
        self.assertTrue(p.all()["x"]["watched"])
        self.assertEqual(p.resume_at("never"), 0)

    def test_settings_defaults(self):
        self.assertEqual(Settings(self.dir / "none.json").get(), {"audioDelayMs": -180, "maxVolume": 70, "turns": True, "phoneData": "auto", "dataLimitGb": 2, "playWhileDownloading": True, "phoneDataOkUntil": 0, "brightness": 5, "mixShowDb": 0, "mixOutDb": {}})


if __name__ == "__main__":
    unittest.main()
