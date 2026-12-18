"""Car games: pairing, downloading game builds, playing, saving, and sending results (python -m unittest)."""

import hashlib
import io
import json
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from backseat.config import Config
from backseat.games import Games, PairError
from backseat.web import App, serve

from tests.test_web import FakePlayer

INDEX = b"<!doctype html><title>Sugar Trail</title>"
RULES = b"var Rules = {};"


def files(*pairs):
    return [{"path": p, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for p, b in pairs]


class FakeSite:
    """The game site's car API, in memory."""

    def __init__(self):
        self.version = "v1"
        self.blobs = {"index.html": INDEX, "rules.js": RULES}
        self.results = []
        self.reject = None  # (code, message) for the next result
        self.offline = False
        self.paired_with = None
        self.downloads = 0

    def __call__(self, url, token=None):
        self.url, self.token = url, token
        return self

    def _check(self):
        if self.offline:
            raise urllib.error.URLError("no route")

    def pair(self, code, name):
        self._check()
        if code != "ABC123":
            raise urllib.error.HTTPError(self.url, 400, "bad", {}, io.BytesIO(b'{"error":"That code didn\'t work."}'))
        self.paired_with = name
        return {"token": "car-token", "carId": 7, "family": {"name": "The Hardys"}}

    def catalog(self):
        self._check()
        return {
            "family": {"name": "The Hardys"},
            "players": [{"id": 11, "name": "Milo", "color": "#1d4ed8", "hubUserId": "hub-milo"},
                        {"id": 12, "name": "Ava", "color": "#b4235a", "hubUserId": None},
                        {"id": 13, "name": "Dad", "color": "#334155", "role": "parent"}],
            "games": [{"id": "sugar-trail", "name": "Sugar Trail", "version": self.version, "color": "#ff8fc7", "minPlayers": 2, "maxPlayers": 4,
                       "files": files(*self.blobs.items())}],
        }

    def file(self, game, version, path):
        self._check()
        self.downloads += 1
        return io.BytesIO(self.blobs[path])

    def result(self, r):
        self._check()
        if self.reject:
            code, msg = self.reject
            self.reject = None
            raise urllib.error.HTTPError(self.url, code, "no", {}, io.BytesIO(json.dumps({"error": msg}).encode()))
        self.results.append(r)
        return {"matchId": r["matchId"], "xp": [{"playerId": "11", "gained": 40}]}


ROSTER = [{"id": "hub-milo", "name": "Milo", "color": "#4cc2ff"}, {"id": "ava", "name": "Ava", "color": "#ff8fc7"}, {"id": "zed", "name": "Zed", "color": "#3ddc97"}]


class GamesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media = Path(self.tmp.name)
        self.site = FakeSite()
        self.g = Games(self.media, "games.example.com", site_factory=self.site)

    def tearDown(self):
        self.tmp.cleanup()

    def paired_with_games(self):
        self.g.pair("", "abc-123", "minivan")
        self.g.sync(home=True)

    def test_pair_uses_the_code_and_keeps_the_token_private(self):
        v = self.g.pair("", "abc 123", "minivan")
        self.assertEqual(v, {"paired": True, "url": "https://games.example.com", "family": "The Hardys"})
        self.assertEqual(self.site.paired_with, "minivan")
        p = self.media / "games" / "pairing.json"
        self.assertEqual(json.loads(p.read_text())["token"], "car-token")
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_pair_errors_are_for_the_grown_ups(self):
        with self.assertRaisesRegex(PairError, "code didn"):
            self.g.pair("", "XYZ999", "car")
        with self.assertRaisesRegex(PairError, "6 letters"):
            self.g.pair("", "12", "car")
        self.assertFalse(self.g.pairing_view()["paired"])

    def test_not_paired_does_nothing(self):
        self.assertEqual(self.g.sync(home=True), {"paired": False})
        self.assertEqual(self.g.installed(), [])

    def test_downloads_games_at_home_only(self):
        self.g.pair("", "ABC123", "car")
        self.g.sync(home=False)
        self.assertEqual(self.g.installed(), [])
        r = self.g.sync(home=True)
        self.assertEqual(r["downloaded"], ["sugar-trail"])
        [game] = self.g.installed()
        self.assertEqual((game["id"], game["version"], game["maxPlayers"]), ("sugar-trail", "v1", 4))
        self.assertEqual(self.g.file("sugar-trail", "v1", "rules.js").read_bytes(), RULES)
        n = self.site.downloads
        self.g.sync(home=True)  # nothing changed: nothing downloaded again
        self.assertEqual(self.site.downloads, n)

    def test_a_bad_download_is_not_installed(self):
        self.g.pair("", "ABC123", "car")
        cat = self.site.catalog
        self.site.catalog = lambda: {**cat(), "games": [{**cat()["games"][0], "files": files(("index.html", b"other bytes"))}]}
        r = self.g.sync(home=True)
        self.assertFalse(r["ok"])
        self.assertIn("didn’t download right", r["error"])
        self.assertEqual(self.g.installed(), [])

    def test_file_paths_stay_inside_the_game(self):
        self.paired_with_games()
        self.assertIsNone(self.g.file("sugar-trail", "v1", "../pairing.json"))
        self.assertIsNone(self.g.file("sugar-trail", "v1", ".complete"))
        self.assertIsNone(self.g.file("../games", "v1", "index.html"))

    def test_players_are_matched_to_the_site_by_hub_id_then_name(self):
        self.paired_with_games()
        ps = self.g.players(ROSTER)
        self.assertEqual([(p["id"], p["playerId"]) for p in ps], [("hub-milo", 11), ("ava", 12), ("zed", None), ("p13", 13)])

    def test_play_save_finish_and_send(self):
        self.paired_with_games()
        players = self.g.players(ROSTER)
        m = self.g.new_match("sugar-trail", [{"kid": "hub-milo"}, {"kid": "zed"}, {"bot": True, "level": "hard"}], {"x": 1}, players)
        self.assertTrue(m["url"].startswith("/games/sugar-trail/v1/index.html?match="))
        self.assertIsNone(m["state"])
        self.g.save(m["matchId"], {"pos": [3, 1, 0]}, "Zed’s turn")
        again = self.g.public(self.g.match(m["matchId"]))
        self.assertEqual((again["state"], again["turn"], again["moves"]), ({"pos": [3, 1, 0]}, "Zed’s turn", 1))
        self.assertEqual(self.g.resume_offer()["matchId"], m["matchId"])

        out = self.g.finish(m["matchId"], {"places": [2, 1, 3], "stats": [{"cards": 9}, {"cards": 8, "bad key!": 1}, {}], "endReason": "Zed got home"})
        self.assertEqual(out["winners"], ["Zed"])
        self.assertIsNone(self.g.resume_offer())
        [waiting] = self.g.outbox()
        self.assertEqual([s["place"] for s in waiting["seats"]], [2, 1, 3])
        self.assertEqual(waiting["seats"][1]["stats"], {"cards": 8})
        self.assertEqual(waiting["seats"][0]["playerId"], 11)
        self.assertTrue(waiting["seats"][2]["bot"])

        self.site.offline = True
        r = self.g.sync(home=False)
        self.assertFalse(r["ok"])
        self.assertEqual(len(self.g.outbox()), 1)  # kept for next time
        self.site.offline = False
        r = self.g.sync(home=False)
        self.assertEqual(r["sent"], 1)
        self.assertEqual(self.g.outbox(), [])
        self.assertEqual(self.site.results[0]["matchId"], m["matchId"])
        self.assertEqual(self.g.admin()["sent"][0]["winners"], ["Zed"])

    def test_a_result_the_site_refuses_stays_with_the_reason(self):
        self.paired_with_games()
        m = self.g.new_match("sugar-trail", [{"kid": "ava"}, {"bot": True}], {}, self.g.players(ROSTER))
        self.g.finish(m["matchId"], {"places": [1, 2]})
        self.site.reject = (422, "Unknown game")
        r = self.g.sync(home=False)
        self.assertEqual(r["failed"], 1)
        self.assertEqual(self.g.admin()["waiting"][0]["error"], "Unknown game")

    def test_seats_are_checked(self):
        self.paired_with_games()
        ps = self.g.players(ROSTER)
        with self.assertRaisesRegex(ValueError, "at least 2"):
            self.g.new_match("sugar-trail", [{"kid": "ava"}], {}, ps)
        with self.assertRaisesRegex(ValueError, "once"):
            self.g.new_match("sugar-trail", [{"kid": "ava"}, {"kid": "ava"}], {}, ps)
        with self.assertRaisesRegex(ValueError, "one kid"):
            self.g.new_match("sugar-trail", [{"bot": True}, {"bot": True}], {}, ps)
        with self.assertRaises(LookupError):
            self.g.new_match("chess", [{"kid": "ava"}, {"bot": True}], {}, ps)

    def test_an_update_keeps_the_version_a_saved_game_uses(self):
        self.paired_with_games()
        m = self.g.new_match("sugar-trail", [{"kid": "ava"}, {"bot": True}], {}, self.g.players(ROSTER))
        self.g.save(m["matchId"], {"a": 1})
        self.site.version = "v2"
        self.site.blobs = {"index.html": INDEX + b"!", "rules.js": RULES}
        self.g.sync(home=True)
        self.assertEqual(self.g.installed()[0]["version"], "v2")
        self.assertTrue((self.media / "games" / "sugar-trail" / "v1" / "index.html").exists())
        self.assertEqual(self.g.unfinished()[0]["version"], "v1")
        self.g.quit(m["matchId"])
        self.g.sync(home=True)
        self.assertFalse((self.media / "games" / "sugar-trail" / "v1").exists())


class GamesWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name) / "media"
        media.mkdir()
        (media / "kids.json").write_text(json.dumps([{"id": "hub-milo", "name": "Milo", "color": "#4cc2ff"}]))
        cfg = Config(server_url="http://x", api_key="k", media_dir=media)
        self.app = App(cfg, player=FakePlayer(), dvd=lambda _d: False)
        self.site = FakeSite()
        self.app.games.site_factory = self.site
        self.app.games.default_url = "https://games.example.com"
        self.app.sync_now = lambda: True
        self.app.games.pair("", "ABC123", "car")
        self.app.games.sync(home=True)
        self.httpd = serve(self.app, 0)
        import threading

        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                return r.status, json.loads(raw) if r.headers.get("Content-Type") == "application/json" else raw
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_a_whole_game_over_http(self):
        code, g = self.call("/api/games")
        self.assertEqual(code, 200)
        self.assertEqual([x["id"] for x in g["games"]], ["sugar-trail"])
        # Milo plays from the Family Hub roster (kids.json lists him; kids with no show picks still count once named).
        code, m = self.call("/api/games/new", {"game": "sugar-trail", "seats": [{"kid": "p12"}, {"bot": True}]})
        self.assertEqual(code, 200, m)
        code, page = self.call(m["url"].split("?")[0])
        self.assertEqual(page, INDEX)
        big = {"board": "x" * 50_000}
        code, r = self.call(f"/api/games/match/{m['matchId']}/save", {"state": big, "turn": "Ava’s turn"})
        self.assertEqual((code, r["moves"]), (200, 1))
        code, got = self.call(f"/api/games/match/{m['matchId']}")
        self.assertEqual(got["state"], big)
        code, r = self.call(f"/api/games/match/{m['matchId']}/finish", {"places": [1, 2]})
        self.assertEqual(r["winners"], ["Ava"])
        code, a = self.call("/api/admin/games")
        self.assertEqual(len(a["waiting"]), 1)
        code, r = self.call(f"/api/games/match/{m['matchId']}")
        self.assertEqual(code, 404)

    def test_pairing_over_http(self):
        code, r = self.call("/api/admin/games/pair", {"url": "", "code": "nope12"})
        self.assertEqual(code, 400)
        self.assertIn("code didn", r["error"])
        code, r = self.call("/api/admin/games/unpair", {})
        self.assertFalse(r["paired"])


if __name__ == "__main__":
    unittest.main()
