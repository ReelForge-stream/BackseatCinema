"""Who's picking: kids' names and colours, their own shows, and taking turns."""

import json
import tempfile
import unittest
from pathlib import Path

from backseat.config import Config
from backseat.kids import Kids, Turns
from backseat.player import played_to_end
from backseat.sync import Library
from backseat.web import App

AVA, BEN = "0f8fad5b-d9cb-469f-a165-70867728950e", "7c9e6679-7425-40de-944b-e07fc1f90ae7"
MOVIE, EP1, EP2 = "a" * 32, "b" * 32, "c" * 32


class FakePlayer:
    def __init__(self):
        self.calls = []

    def play(self, files, start, title, info=None):
        self.info = info
        self.calls.append(([f.name for f in files], title))

    def status(self):
        return {"playing": False, "title": None}

    def set_audio_delay(self, ms):
        pass


class KidsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_names_and_colours_from_the_manifest_are_cleaned(self):
        k = Kids(self.dir / "kids.json")
        k.save([
            {"kid": AVA.upper(), "name": "  Ava\x07 ", "color": "#4CC2FF"},
            {"kid": BEN, "name": None, "color": "url(x)"},
            {"kid": "../etc", "name": "x"},
            {"kid": AVA, "name": "dupe"},
        ])
        self.assertEqual(k.saved(), [{"id": AVA, "name": "Ava", "color": "#4cc2ff"}, {"id": BEN, "name": None, "color": None}])

    def test_roster_only_kids_with_shows_and_fills_in_missing_names(self):
        k = Kids(self.dir / "kids.json")
        k.save([{"kid": "gone", "name": "Old"}, {"kid": BEN, "name": "Ben", "color": "#ff8fc7"}])
        entries = {MOVIE: {"kids": [AVA, BEN]}, EP1: {"kids": [BEN]}}
        r = k.roster(entries)
        self.assertEqual([(x["id"], x["name"], x["count"]) for x in r], [(BEN, "Ben", 2), (AVA, "Kid 2", 1)])
        self.assertRegex(r[1]["color"], r"^#[0-9a-f]{6}$")

    def test_no_kids_file_from_an_older_reelforge(self):
        r = Kids(self.dir / "none.json").roster({MOVIE: {"kids": [AVA]}, EP1: {"kids": [BEN]}})
        self.assertEqual([x["name"] for x in r], ["Kid 1", "Kid 2"])

    def test_the_turn_passes_to_the_kid_after_whoever_picked(self):
        t = Turns(self.dir / "turn.json")
        ids = [AVA, BEN]
        self.assertEqual(t.view(ids)["up"], AVA)
        t.started(AVA)
        ended = t.finished(ids, "Rocket Pups", {"id": EP2, "label": "Episode 2"})
        self.assertEqual((ended["by"], ended["next"], ended["seq"]), (AVA, BEN, 1))
        self.assertEqual(t.view(ids)["up"], BEN)
        t.started(BEN)
        self.assertEqual(t.finished(ids, "Moon Camp", None)["next"], AVA)  # round and round

    def test_watching_together_uses_up_nobodys_turn(self):
        t = Turns(self.dir / "turn.json")
        t.started(AVA)
        t.finished([AVA, BEN], "x", None)
        t.started(None)
        self.assertEqual(t.finished([AVA, BEN], "x", None)["next"], BEN)

    def test_played_to_the_end(self):
        self.assertTrue(played_to_end(1300, 1320))
        self.assertTrue(played_to_end(5000, 5040))
        self.assertFalse(played_to_end(600, 1320))  # ✕ in the middle
        self.assertFalse(played_to_end(10, 0))


class TurnsInTheAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name)
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=media)
        lib = Library(media)
        entries = {
            MOVIE: {"itemId": MOVIE, "title": "Moon Camp", "kind": "movie", "durationSeconds": 5040, "kids": [AVA, BEN]},
            EP1: {"itemId": EP1, "title": "Blast Off", "kind": "episode", "seriesId": "s", "seriesName": "Rocket Pups", "season": 1, "episode": 1, "durationSeconds": 660, "kids": [AVA]},
            EP2: {"itemId": EP2, "title": "Moon Pancakes", "kind": "episode", "seriesId": "s", "seriesName": "Rocket Pups", "season": 1, "episode": 2, "durationSeconds": 660, "kids": [AVA]},
        }
        for k, e in entries.items():
            lib.video(k).write_bytes(b"v")
            e.update(sizeBytes=1, sha256="x")
        lib.save(entries)
        Kids(media / "kids.json").save([{"kid": AVA, "name": "Ava", "color": "#4cc2ff"}, {"kid": BEN, "name": "Ben", "color": "#ff8fc7"}])
        self.player = FakePlayer()
        self.app = App(self.cfg, player=self.player, dvd=lambda _d: False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_library_says_who_picked_what_and_whose_turn_it_is(self):
        lib = self.app.library()
        self.assertEqual([k["name"] for k in lib["kids"]], ["Ava", "Ben"])
        self.assertEqual(lib["movies"][0]["kids"], sorted([AVA, BEN]))
        self.assertEqual(lib["shows"][0]["kids"], [AVA])
        self.assertEqual(lib["turn"], {"enabled": True, "up": AVA, "seq": 0, "ended": None, "playing": None})

    def test_with_turns_an_episode_plays_alone_and_the_end_passes_the_turn(self):
        self.app.play(EP1, AVA)
        self.assertEqual(self.player.calls[-1], ([f"{EP1}.mp4"], "Rocket Pups"))
        self.app.on_end(EP1, finished=True)
        ended = self.app.status()["turn"]["ended"]
        self.assertEqual((ended["by"], ended["next"], ended["title"]), (AVA, BEN, "Rocket Pups"))
        self.assertEqual(ended["nextEpisode"], {"id": EP2, "show": "Rocket Pups", "label": "Episode 2"})

    def test_stopping_early_doesnt_pass_the_turn(self):
        self.app.play(MOVIE, AVA)
        self.app.on_end(MOVIE, finished=False)
        self.assertEqual(self.app.status()["turn"], {"enabled": True, "up": AVA, "seq": 0, "ended": None, "playing": AVA})

    def test_turns_off_episodes_play_on_and_nothing_passes(self):
        self.app.settings.update({"turns": False})
        self.app.play(EP1, AVA)
        self.assertEqual(self.player.calls[-1][0], [f"{EP1}.mp4", f"{EP2}.mp4"])
        self.app.on_end(EP2, finished=True)
        self.assertFalse(self.app.status()["turn"]["enabled"])
        self.assertEqual(self.app.status()["turn"]["seq"], 0)

    def test_a_kid_not_on_the_player_counts_as_watching_together(self):
        self.app.play(MOVIE, "someone-else")
        self.assertIsNone(json.loads((self.cfg.media_dir / "turn.json").read_text())["playing"])


if __name__ == "__main__":
    unittest.main()
