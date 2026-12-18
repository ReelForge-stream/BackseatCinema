"""The headphones screen's server side: transmitters, test chime, restart sound, restart the Pi. No PipeWire needed."""

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

from backseat.audio import Audio, chime_wav, power_off, reboot
from backseat.config import Config
from backseat.web import App, serve


def sink(name, bus="", desc=""):
    return {"index": 1, "name": name, "description": desc, "properties": {"device.bus_path": bus} if bus else {}}


SINKS = [
    sink("alsa_output.platform-107c706400.hdmi.hdmi-stereo", desc="Built-in Audio"),
    sink("alsa_output.usb-Avantree_DG80-00.analog-stereo", "platform-xhci-hcd.1-usb-0:1:1.0", "DG80 Analog Stereo"),
    sink("backseat_headphones", desc="All headphones"),
    sink("alsa_output.usb-Avantree_DG80-01.analog-stereo", "platform-xhci-hcd.0-usb-0:1:1.0", "DG80 Analog Stereo"),
]


class FakeSystem:
    """Answers pactl and systemctl like a Pi would."""

    def __init__(self, sinks=SINKS, json_ok=True, restart_ok=True):
        self.sinks = sinks
        self.json_ok = json_ok
        self.restart_ok = restart_ok
        self.calls = []
        self.started = []

    def run(self, args, timeout=10):
        self.calls.append(args)
        ok = lambda out="": subprocess.CompletedProcess(args, 0, out, "")
        if args[:4] == ["pactl", "-f", "json", "list"]:
            return ok(json.dumps(self.sinks)) if self.json_ok else subprocess.CompletedProcess(args, 1, "", "unknown option")
        if args[:3] == ["pactl", "list", "short"]:
            return ok("".join(f"{i}\t{s['name']}\tPipeWire\ts16le 2ch 48000Hz\tSUSPENDED\n" for i, s in enumerate(self.sinks)))
        if args[0] == "systemctl":
            return ok() if self.restart_ok else subprocess.CompletedProcess(args, 1, "", "failed")
        return ok()

    def popen(self, args):
        self.started.append(args)


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = Config(server_url="http://x", api_key="k", media_dir=self.dir)
        self.sys = FakeSystem()
        self.audio = Audio(self.cfg, self.dir, run=self.sys.run, popen=self.sys.popen, wait_seconds=1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_the_transmitters_in_port_order_with_their_headphones(self):
        st = self.audio.status()
        self.assertTrue(st["soundServer"])
        self.assertTrue(st["combined"])
        a, b = st["transmitters"]
        self.assertEqual((a["id"], a["sink"]), ("A", "alsa_output.usb-Avantree_DG80-01.analog-stereo"))  # xhci-hcd.0 first
        self.assertEqual(b["sink"], "alsa_output.usb-Avantree_DG80-00.analog-stereo")
        self.assertEqual([h["name"] for h in a["headphones"]], ["Red", "Blue"])
        self.assertEqual([h["name"] for h in b["headphones"]], ["Green", "Yellow"])

    def test_a_missing_transmitter_still_shows_as_not_found(self):
        self.sys.sinks = SINKS[:3]
        a, b = self.audio.status()["transmitters"]
        self.assertTrue(a["found"])
        self.assertFalse(b["found"])
        with self.assertRaisesRegex(LookupError, "Transmitter B isn't plugged in"):
            self.audio.test("B")

    def test_no_sound_system_and_no_all_headphones_output(self):
        self.sys.sinks = [s for s in SINKS if s["name"] != "backseat_headphones"]
        self.assertFalse(self.audio.status()["combined"])
        dead = Audio(self.cfg, self.dir, run=lambda a, timeout=10: (_ for _ in ()).throw(FileNotFoundError("pactl")), popen=self.sys.popen)
        st = dead.status()
        self.assertFalse(st["soundServer"])
        self.assertEqual([t["found"] for t in st["transmitters"]], [False, False])

    def test_older_pactl_without_json(self):
        self.sys.json_ok = False
        st = self.audio.status()
        self.assertEqual([t["found"] for t in st["transmitters"]], [True, True])
        self.assertTrue(st["combined"])

    def test_test_sound_plays_on_that_transmitter_only(self):
        r = self.audio.test("B")
        self.assertEqual(r["playing"], "B")
        args = self.sys.started[-1]
        self.assertEqual(args[:2], ["paplay", "--device=alsa_output.usb-Avantree_DG80-00.analog-stereo"])
        with wave.open(args[2]) as w:
            self.assertEqual((w.getnchannels(), w.getframerate()), (2, 48000))
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), 3.6, places=1)
        with self.assertRaises(LookupError):
            self.audio.test("Z")

    def test_restart_sound_puts_the_default_and_volume_cap_back(self):
        r = self.audio.restart(70)
        self.assertEqual(r, {"restarted": True, "combined": True})
        self.assertIn(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"], self.sys.calls)
        self.assertIn(["pactl", "set-default-sink", "backseat_headphones"], self.sys.calls)
        self.assertIn(["pactl", "set-sink-volume", "backseat_headphones", "70%"], self.sys.calls)
        self.sys.restart_ok = False
        with self.assertRaises(RuntimeError):
            self.audio.restart(70)

    def test_power_off_uses_only_the_allowed_sudo_command(self):
        seen = []
        power_off(lambda a: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
        self.assertEqual(seen, [["sudo", "-n", "/usr/bin/systemctl", "poweroff"]])
        with self.assertRaises(RuntimeError):
            power_off(lambda a: subprocess.CompletedProcess(a, 1, "", "a password is required"))

    def test_reboot_uses_only_the_allowed_sudo_command(self):
        seen = []
        reboot(lambda a: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
        self.assertEqual(seen, [["sudo", "-n", "/usr/bin/systemctl", "reboot"]])
        with self.assertRaises(RuntimeError):
            reboot(lambda a: subprocess.CompletedProcess(a, 1, "", "a password is required"))

    def test_chime_is_written_once(self):
        p = chime_wav(self.dir / "c.wav")
        before = p.stat().st_mtime_ns
        chime_wav(p)
        self.assertEqual(p.stat().st_mtime_ns, before)


class HeadphoneEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        media = Path(self.tmp.name)
        cfg = Config(server_url="http://x", api_key="k", media_dir=media)
        self.sys = FakeSystem()
        self.reboots = []
        audio = Audio(cfg, media, run=self.sys.run, popen=self.sys.popen, wait_seconds=1)
        self.offs = []
        self.app = App(cfg, player=_NoPlayer(), dvd=lambda _d: False, audio=audio, reboot=lambda: self.reboots.append(1), power_off=lambda: self.offs.append(1))
        self.httpd = serve(self.app, 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_audio_status_includes_the_lip_sync_and_volume_settings(self):
        status, a = self.call("/api/audio")
        self.assertEqual(status, 200)
        self.assertEqual(len(a["transmitters"]), 2)
        self.assertEqual({k: a["settings"][k] for k in ("audioDelayMs", "maxVolume")}, {"audioDelayMs": -180, "maxVolume": 70})
        self.assertEqual(self.call("/api/admin")[1]["audio"]["combined"], True)

    def test_test_restart_and_reboot(self):
        self.assertEqual(self.call("/api/audio/test", {"id": "a"})[1]["playing"], "A")
        status, body = self.call("/api/audio/test", {"id": "C"})
        self.assertEqual(status, 404)
        self.assertEqual(self.call("/api/audio/restart", {})[1]["restarted"], True)
        self.sys.restart_ok = False
        status, body = self.call("/api/audio/restart", {})
        self.assertEqual(status, 503)
        self.assertIn("restarting the Pi", body["error"])
        self.assertEqual(self.call("/api/system/reboot", {})[1], {"restarting": True})
        self.assertEqual(self.reboots, [1])
        self.assertEqual(self.call("/api/system/power-off", {})[1], {"poweringOff": True})
        self.assertEqual(self.offs, [1])
        self.assertEqual(self.app.player.stopped, 2)  # restart and power-off both stop the show first, so its spot is saved


class _NoPlayer:
    stopped = 0

    def stop(self):
        self.stopped += 1

    def status(self):
        return {"playing": False, "title": None}

    def set_audio_delay(self, ms):
        pass


if __name__ == "__main__":
    unittest.main()
