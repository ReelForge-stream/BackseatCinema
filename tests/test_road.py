"""On the road: Wi-Fi networks, phone-hotspot downloads within a daily limit, and playing shows still coming."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import date
from pathlib import Path

from backseat.config import Config
from backseat.network import DataUsage, Networks, Wifi, phone_data_allowed, split_terse
from backseat.sync import Library, Server, sync
from backseat.web import App, serve
from tests.test_sync import FakeReelForge

AUTO = {"phoneData": "auto", "dataLimitGb": 2}


def done(args, out="", code=0):
    return subprocess.CompletedProcess(args, code, out, "")


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=Path(self.tmp.name), home_ssids=["Hardy Home"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_home_away_offline(self):
        n = Networks(self.cfg)
        self.assertEqual(n.where("Hardy Home"), "home")
        self.assertEqual(n.where("Cade's iPhone"), "away")
        self.assertEqual(n.where(None), "offline")
        n.set("Grandma's Wi-Fi", "home")  # added on the car screen
        self.assertEqual(n.where("Grandma's Wi-Fi"), "home")
        # No home networks at all: everywhere is home (how it worked before).
        self.assertEqual(Networks(Config(server_url="x", api_key="k", media_dir=Path(self.tmp.name) / "n")).where(None), "home")

    def test_phone_data_meter_resets_each_day(self):
        day = [date(2026, 12, 20)]
        u = DataUsage(Path(self.tmp.name), today=lambda: day[0])
        u.add(700 * 1024**2)
        u.add(100 * 1024**2)
        self.assertEqual(u.used(), 800 * 1024**2)
        self.assertEqual(u.left(2), 2 * 1024**3 - 800 * 1024**2)
        day[0] = date(2026, 12, 21)
        self.assertEqual(u.used(), 0)

    def test_phone_data_modes(self):
        self.assertTrue(phone_data_allowed({"phoneData": "auto"}))
        self.assertFalse(phone_data_allowed({"phoneData": "never"}))
        self.assertFalse(phone_data_allowed({"phoneData": "ask", "phoneDataOkUntil": 0}))
        self.assertTrue(phone_data_allowed({"phoneData": "ask", "phoneDataOkUntil": time.time() + 60}))

    def test_unchanged_files_arent_rewritten(self):
        from backseat.sync import write_if_changed

        f = Path(self.tmp.name) / "m.json"
        write_if_changed(f, {"items": [1]})
        before = f.stat().st_mtime_ns
        time.sleep(0.02)
        write_if_changed(f, {"items": [1]})
        self.assertEqual(f.stat().st_mtime_ns, before)
        write_if_changed(f, {"items": [2]})
        self.assertNotEqual(f.stat().st_mtime_ns, before)

    def test_nmcli_escapes(self):
        self.assertEqual(split_terse(r"yes:Cade\:s iPhone:70"), ["yes", "Cade:s iPhone", "70"])


class FakeNmcli:
    def __init__(self, up_ok=True):
        self.calls = []
        self.up_ok = up_ok
        self.conns = {"preconfigured": "Hardy Home"}

    def __call__(self, args, timeout=20):
        self.calls.append(args)
        a = args[1:]
        if a[:4] == ["-t", "-f", "ACTIVE,SSID,SIGNAL", "dev"]:
            return done(args, "no:Hardy Home:40\nyes:Cade's iPhone:72\n")
        if a[:4] == ["-t", "-f", "NAME,TYPE", "connection"]:
            return done(args, "".join(f"{n}:802-11-wireless\n" for n in self.conns) + "Wired connection 1:802-3-ethernet\n")
        if a[:2] == ["-g", "802-11-wireless.ssid"]:
            return done(args, self.conns.get(a[-1], "") + "\n")
        if a[:4] == ["-t", "-f", "SSID,SIGNAL,SECURITY", "dev"]:
            return done(args, "Cade's iPhone:72:WPA2\nHardy Home:40:WPA2\nHardy Home:55:WPA2\n:30:WPA2\nGas station:20:\n")
        if a[:2] == ["connection", "add"]:
            self.conns[a[a.index("con-name") + 1]] = a[a.index("ssid") + 1]
            return done(args)
        if a[:2] == ["connection", "delete"]:
            return done(args) if self.conns.pop(a[-1], None) else done(args, code=10)
        if a[:2] == ["connection", "up"]:
            return done(args) if self.up_ok else done(args, code=4)
        return done(args, code=2)


class WifiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=Path(self.tmp.name), home_ssids=["Hardy Home"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_scan_and_adding_a_hotspot(self):
        nm = FakeNmcli()
        w = Wifi(Networks(self.cfg), run=nm)
        st = w.status()
        self.assertEqual(st["current"], {"ssid": "Cade's iPhone", "signal": 72})
        self.assertEqual(st["where"], "away")
        self.assertEqual(st["networks"], [{"ssid": "Hardy Home", "kind": "home", "connected": False}])
        self.assertEqual([n["ssid"] for n in w.scan()], ["Cade's iPhone", "Hardy Home", "Gas station"])
        self.assertFalse(w.scan()[2]["secure"])

        w.add("Cade's iPhone", "roadtrip26", "hotspot")
        add = next(c for c in nm.calls if c[1:3] == ["connection", "add"])
        self.assertIn("connection.metered", add)
        self.assertEqual(add[add.index("connection.metered") + 1], "yes")
        self.assertEqual(add[add.index("wifi-sec.psk") + 1], "roadtrip26")
        self.assertEqual(Networks(self.cfg).kinds()["Cade's iPhone"], "hotspot")

    def test_a_wrong_password_isnt_kept(self):
        nm = FakeNmcli(up_ok=False)
        w = Wifi(Networks(self.cfg), run=nm)
        with self.assertRaisesRegex(RuntimeError, "Check the password"):
            w.add("Mom's Pixel", "wrongpass", "hotspot")
        self.assertNotIn("Mom's Pixel", nm.conns)
        self.assertNotIn("Mom's Pixel", Networks(self.cfg).kinds())
        with self.assertRaises(ValueError):
            w.add("x", "short", "hotspot")

    def test_forgetting_finds_the_connection_by_its_wifi_name(self):
        nm = FakeNmcli()
        Wifi(Networks(self.cfg), run=nm).forget("Hardy Home")
        self.assertIn(["nmcli", "connection", "delete", "id", "preconfigured"], nm.calls)


class HotspotSyncTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeReelForge()
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name) / "media"
        # The home address doesn't answer on the road; the away address (home.reelforge.stream) does.
        self.cfg = Config(server_url="http://127.0.0.1:9", away_url=self.fake.url, api_key="k", media_dir=media,
                          home_ssids=["Hardy Home"], min_free_gb=0)
        self.usage = DataUsage(media)

    def tearDown(self):
        self.fake.httpd.shutdown()
        self.tmp.cleanup()

    def test_on_a_hotspot_downloads_through_the_away_address_and_counts_the_data(self):
        a = self.fake.add("Moon Camp", size=300_000)
        r = sync(self.cfg, ssid="Cade's iPhone", settings=AUTO, usage=self.usage)
        self.assertEqual(r.downloaded, ["Moon Camp"])
        self.assertGreaterEqual(self.usage.used(), 300_000)
        self.assertEqual(r.phone_bytes, self.usage.used())
        self.assertTrue(Library(self.cfg.media_dir).video(a).exists())

    def test_stops_at_the_daily_limit_next_up_first(self):
        self.fake.add("First pick", size=300_000)
        self.fake.add("Second pick", size=300_000)
        limit = {"phoneData": "auto", "dataLimitGb": 450_000 / 1024**3}
        r = sync(self.cfg, ssid="Cade's iPhone", settings=limit, usage=self.usage)
        self.assertEqual(r.downloaded, ["First pick"])
        self.assertEqual(r.skipped_for_data, ["Second pick"])

    def test_never_ask_and_offline(self):
        self.fake.add("Moon Camp")
        for settings in ({"phoneData": "never"}, {"phoneData": "ask", "phoneDataOkUntil": 0}):
            r = sync(self.cfg, ssid="Cade's iPhone", settings=settings, usage=self.usage)
            self.assertTrue(r.away)
            self.assertEqual(r.downloaded, [])
        self.assertTrue(sync(self.cfg, ssid=None, settings=AUTO).away)
        ok = {"phoneData": "ask", "phoneDataOkUntil": time.time() + 3600}
        self.assertEqual(sync(self.cfg, ssid="Cade's iPhone", settings=ok, usage=self.usage).downloaded, ["Moon Camp"])

    def test_nothing_downloads_when_the_shows_drive_is_missing(self):
        self.fake.add("Moon Camp")
        self.cfg.require_data_disk = True  # the temp folder's parent isn't a mount point
        r = sync(self.cfg, ssid="Cade's iPhone", settings=AUTO, usage=self.usage)
        self.assertTrue(r.away)
        self.assertEqual(r.downloaded, [])
        self.assertFalse(self.cfg.media_dir.exists())

    def test_at_home_posters_come_first_and_the_manifest_is_kept(self):
        self.cfg.server_url, self.cfg.away_url = self.fake.url, ""
        self.cfg.min_free_gb = 10**9  # no room for videos
        a = self.fake.add("Moon Camp")
        sync(self.cfg, server=Server(self.cfg), ssid="Hardy Home")
        lib = Library(self.cfg.media_dir)
        self.assertTrue(lib.poster(a).exists())
        self.assertEqual(json.loads((lib.root / "manifest.json").read_text())["items"][0]["title"], "Moon Camp")
        self.assertEqual(self.usage.used(), 0)  # home Wi-Fi isn't phone data


class FakePlayer:
    def __init__(self):
        self.calls = []

    def play(self, files, start, title, info=None):
        self.info = info
        self.calls.append(([str(f) for f in files], start, title))

    def status(self):
        return {"playing": False, "title": None}

    def set_audio_delay(self, ms):
        pass


class ComingTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeReelForge()
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name) / "media"
        self.cfg = Config(server_url="http://127.0.0.1:9", away_url=self.fake.url, api_key="k", media_dir=media,
                          home_ssids=["Hardy Home"], min_free_gb=0, web_port=0)
        self.here = self.fake.add("Rocket Pups 1", kind="episode", seriesId="s", seriesName="Rocket Pups", season=1, episode=1)
        self.coming = self.fake.add("Rocket Pups 2", size=400_000, kind="episode", seriesId="s", seriesName="Rocket Pups", season=1, episode=2)
        # One downloaded at home; then the manifest says episode 2 is ready too.
        cfg_home = Config(server_url=self.fake.url, api_key="k", media_dir=media, min_free_gb=0)
        sync(cfg_home, server=Server(cfg_home), check_ssid=False)
        lib = Library(media)
        lib.video(self.coming).unlink()
        lib.edit(lambda e: e.pop(self.coming))
        self.player = FakePlayer()
        self.app = App(self.cfg, player=self.player, dvd=lambda _d: False, wifi=Wifi(Networks(self.cfg), run=FakeNmcli()))
        self.app.net = {"where": "away", "ssid": "Cade's iPhone", "reachable": True}

    def tearDown(self):
        self.fake.httpd.shutdown()
        self.tmp.cleanup()

    def episodes(self):
        return self.app.library()["shows"][0]["episodes"]

    def test_a_show_still_coming_is_listed_and_can_play_on_the_hotspot(self):
        here, coming = self.episodes()
        self.assertTrue(here["here"])
        self.assertEqual((coming["here"], coming["canPlay"], coming["pct"]), (False, True, 0))
        self.assertEqual(self.app.library()["net"]["coming"], 1)

    def test_why_it_cant_play_yet(self):
        self.app.net = {"where": "offline", "ssid": None, "reachable": False}
        self.assertEqual(self.episodes()[1]["why"], "home")
        self.app.net = {"where": "away", "ssid": "Cade's iPhone", "reachable": True}
        self.app.usage.add(2 * 1024**3)
        self.assertEqual(self.episodes()[1]["why"], "data")
        with self.assertRaisesRegex(LookupError, "enough phone data left"):
            self.app.play(self.coming)

    def test_playing_it_downloads_it_and_streams_the_part_already_here(self):
        httpd = serve(self.app, 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            self.app.cfg.web_port = httpd.server_address[1]
            r = self.app.play(self.coming)
            self.assertTrue(r["streaming"])
            url = self.player.calls[-1][0][0]
            self.assertTrue(url.endswith(f"/stream/{self.coming}.mp4"))
            with urllib.request.urlopen(url) as resp:
                self.assertEqual(resp.read(), self.fake.files[self.coming])
            self.app._jobs[self.coming].join(10)
            self.assertTrue(self.episodes()[1]["here"])  # finished: in the library now
            self.assertGreaterEqual(self.app.usage.used(), 400_000)
            req = urllib.request.Request(url, headers={"Range": "bytes=100-"})
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 206)
                self.assertEqual(resp.read(), self.fake.files[self.coming][100:])
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_streaming_waits_for_bytes_still_coming(self):
        lib = self.app.lib
        part = lib.part(self.coming)
        data = self.fake.files[self.coming]
        part.write_bytes(data[:1000])
        httpd = serve(self.app, 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def finish():
            time.sleep(0.6)
            with open(part, "ab") as f:
                f.write(data[1000:])

        threading.Thread(target=finish).start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/stream/{self.coming}.mp4") as resp:
                self.assertEqual(resp.headers["Content-Length"], str(len(data)))
                self.assertEqual(resp.read(), data)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_keep_watching_after_a_stop(self):
        self.app.progress.save(self.here, 300, 660)
        self.app.turns.started("ava")
        offer = self.app.library()["resume"]
        self.assertEqual((offer["id"], offer["title"], offer["label"], offer["kid"]), (self.here, "Rocket Pups", "Episode 1", "ava"))


if __name__ == "__main__":
    unittest.main()
