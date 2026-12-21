"""The sun button (screen brightness) and the sound mixer (extra gain on the show and on each transmitter)."""

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from backseat.audio import Audio, gain_percent
from backseat.config import Config
from backseat.display import Display, HARDWARE_PERCENT, SOFTWARE_DIM
from backseat.player import Settings, gain_step, mpv_args, show_gain_filter
from backseat.web import App, serve
from tests.test_web import FakePlayer


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_backlight_first(self):
        bl = self.root / "10-0045"
        bl.mkdir()
        (bl / "max_brightness").write_text("255\n")
        (bl / "brightness").write_text("255\n")
        d = Display(run=lambda *a, **k: self.fail("no ddcutil when there's a backlight"), backlight_root=self.root)
        self.assertEqual(d.detect(), "backlight")
        v = d.apply(1)
        self.assertEqual(v, {"level": 1, "mode": "backlight", "dim": 0.0, "checked": True})
        self.assertEqual((bl / "brightness").read_text(), str(round(255 * HARDWARE_PERCENT[1] / 100)))
        d.apply(5)
        self.assertEqual((bl / "brightness").read_text(), "255")

    def test_ddc_monitor(self):
        calls = []
        sent = threading.Event()

        def run(args, timeout=10):
            calls.append(args)
            if args[-2:] == ["getvcp", "10"]:
                return done(out="VCP 10 C 80 100\n")
            sent.set()
            return done()

        d = Display(run=run, backlight_root=self.root / "none")
        self.assertEqual(d.detect(), "ddc")
        self.assertEqual(d.apply(3)["dim"], 0.0)  # the monitor dims itself: no dark layer
        self.assertTrue(sent.wait(2))
        self.assertIn(["ddcutil", "--noverify", "setvcp", "10", str(HARDWARE_PERCENT[3])], calls)

    def test_software_when_the_screen_cant_be_told(self):
        d = Display(run=lambda args, timeout=10: done(1, err="No monitor detected"), backlight_root=self.root / "none")
        self.assertEqual(d.detect(), "software")
        self.assertEqual(d.apply(2), {"level": 2, "mode": "software", "dim": SOFTWARE_DIM[2], "checked": True})
        self.assertEqual(d.apply(99)["level"], 5)
        self.assertEqual(d.apply(5)["dim"], 0.0)

    def test_ddcutil_missing(self):
        def run(args, timeout=10):
            raise FileNotFoundError("ddcutil")
        self.assertEqual(Display(run=run, backlight_root=self.root / "none").detect(), "software")


class GainTests(unittest.TestCase):
    def test_steps_of_five_up_to_thirty(self):
        self.assertEqual([gain_step(v) for v in (0, 4, 5, 12, 13, 30, 45, -5, "x", None, True)], [0, 5, 5, 10, 15, 30, 30, 0, 0, 0, 0])

    def test_pactl_percent_is_cubic(self):
        self.assertEqual(gain_percent(0), 100)
        self.assertEqual(gain_percent(30), 316)
        self.assertEqual(gain_percent(20), 215)

    def test_show_gain_goes_through_a_limiter(self):
        self.assertEqual(show_gain_filter(0), "")
        f = show_gain_filter(30)
        self.assertTrue(f.startswith("lavfi=[alimiter=level_in=31.62"))
        self.assertIn("level=0", f)  # auto-level would undo the boost

    def test_settings_keep_the_mixer(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Settings(Path(tmp) / "settings.json")
            got = s.update({"mixShowDb": 17, "mixOutDb": {"a": 12, "B": 40, "1": 5}, "brightness": 9})
            self.assertEqual((got["mixShowDb"], got["mixOutDb"], got["brightness"]), (15, {"A": 10, "B": 30}, 5))

    def test_mpv_gets_the_gain_and_the_brightness(self):
        cfg = Config(server_url="http://x", api_key="k", media_dir=Path("/m"))
        s = {**Settings.DEFAULTS, "mixShowDb": 10}
        args = mpv_args([Path("/m/a.mp4")], 0, s, cfg, Path("/run/s.sock"), "A", {"backseat-level": 3, "backseat-dim": "0.30"})
        self.assertIn(f"--af={show_gain_filter(10)}", args)
        self.assertIn("--script-opts=backseat-now=/run/backseat-now.json,backseat-level=3,backseat-dim=0.30", args)
        self.assertFalse(any(a.startswith("--af") for a in mpv_args([Path("/m/a.mp4")], 0, Settings.DEFAULTS, cfg, Path("/run/s.sock"), "A")))


class TransmitterGainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=Path(self.tmp.name))
        self.sinks = [
            {"name": "alsa_output.usb-A-00.analog-stereo", "description": "TX A", "properties": {"device.bus_path": "usb-1.1"}},
            {"name": "alsa_output.usb-B-00.analog-stereo", "description": "TX B", "properties": {"device.bus_path": "usb-1.2"}},
            {"name": "backseat_headphones", "description": "All", "properties": {}},
        ]
        self.calls = []

        def run(args, timeout=10):
            if args[:3] == ["pactl", "-f", "json"]:
                return done(out=json.dumps(self.sinks))
            self.calls.append(args)
            return done()

        self.audio = Audio(self.cfg, Path(self.tmp.name), run=run)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_transmitter_gets_its_boost_once(self):
        self.audio.apply_gains({"A": 10})
        self.assertEqual(self.calls, [
            ["pactl", "set-sink-volume", "alsa_output.usb-A-00.analog-stereo", "147%"],
            ["pactl", "set-sink-volume", "alsa_output.usb-B-00.analog-stereo", "100%"],
        ])
        self.calls.clear()
        self.audio.apply_gains({"A": 10})
        self.assertEqual(self.calls, [])  # nothing changed
        self.audio.apply_gains({"A": 10}, force=True)
        self.assertEqual(len(self.calls), 2)

    def test_replugged_transmitter_is_set_again(self):
        self.audio.apply_gains({"B": 30})
        gone = self.sinks.pop(1)
        self.audio.apply_gains({"B": 30})
        self.calls.clear()
        self.sinks.insert(1, gone)
        self.audio.apply_gains({"B": 30})
        self.assertEqual(self.calls, [["pactl", "set-sink-volume", "alsa_output.usb-B-00.analog-stereo", "316%"]])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name) / "media"
        media.mkdir()
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=media)
        self.player = FakePlayer()
        self.set_calls = []

        def run(args, timeout=10):
            if args[:3] == ["pactl", "-f", "json"]:
                return done(out=json.dumps([{"name": "alsa_output.usb-A", "description": "", "properties": {}}]))
            self.set_calls.append(args)
            return done()

        display = Display(run=lambda args, timeout=10: done(1), backlight_root=media / "none")
        display.detect()
        self.app = App(self.cfg, player=self.player, dvd=lambda _d: False, audio=Audio(self.cfg, media, run=run), display=display)
        self.httpd = serve(self.app, 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_brightness(self):
        self.assertEqual(self.call("/api/display")["level"], 5)
        v = self.call("/api/display", {"level": 2})
        self.assertEqual((v["level"], v["mode"], v["dim"]), (2, "software", SOFTWARE_DIM[2]))
        self.assertEqual(self.call("/api/display")["level"], 2)  # remembered
        self.assertIn(("dim", SOFTWARE_DIM[2], 2), self.player.calls)  # a show playing darkens too
        self.assertEqual(self.app.player_opts()["backseat-level"], 2)

    def test_mixer(self):
        got = self.call("/api/audio/mixer", {"showDb": 15, "outDb": {"A": 25}})
        self.assertEqual((got["settings"]["mixShowDb"], got["settings"]["mixOutDb"]), (15, {"A": 25}))
        self.assertIn(("gain", 15), self.player.calls)
        self.assertIn(["pactl", "set-sink-volume", "alsa_output.usb-A", f"{gain_percent(25)}%"], self.set_calls)
        got = self.call("/api/audio/mixer", {"outDb": {"B": 5}})
        self.assertEqual(got["settings"]["mixOutDb"], {"A": 25, "B": 5})


if __name__ == "__main__":
    unittest.main()
