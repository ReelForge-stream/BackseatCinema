"""setup.sh --data-disk: the partition it asks sfdisk for has to work on a GPT drive (it once didn't: type=83)."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SETUP = Path(__file__).resolve().parent.parent / "setup.sh"


class DataDiskTests(unittest.TestCase):
    def script(self) -> str:
        m = re.search(r"^DATA_PARTITION='([^']*)'", SETUP.read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(m, "setup.sh should set DATA_PARTITION")
        return m.group(1)

    def test_gpt_partition_type(self):
        self.assertNotIn("83", self.script())  # an MBR code: sfdisk refuses it with --label gpt

    @unittest.skipUnless(shutil.which("sfdisk"), "needs sfdisk (util-linux)")
    def test_sfdisk_makes_one_linux_partition_on_an_image(self):
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "drive.img"
            with open(img, "wb") as f:
                f.truncate(64 * 1024 * 1024)
            r = subprocess.run(["sfdisk", "-q", "--wipe-partitions", "always", "--label", "gpt", str(img)], input=self.script(), text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            dump = subprocess.run(["sfdisk", "--dump", str(img)], text=True, capture_output=True, check=True).stdout
            parts = [line for line in dump.splitlines() if line.startswith(str(img))]
            self.assertEqual(len(parts), 1)
            self.assertIn("0FC63DAF-8483-4772-8E79-3D69D8477DE4", parts[0].upper())  # Linux filesystem


if __name__ == "__main__":
    unittest.main()


class ControlsTests(unittest.TestCase):
    LUA = SETUP.parent / "config/mpv/scripts/backseat-controls.lua"

    def test_setup_installs_our_controls_and_takes_uosc_out(self):
        setup = SETUP.read_text(encoding="utf-8")
        self.assertIn("scripts/backseat-controls.lua", setup)
        self.assertIn('rm -rf "$MPV_DIR/scripts/uosc"', setup)
        self.assertNotIn("UOSC_URL", setup)

    @unittest.skipUnless(shutil.which("luac") or shutil.which("luajit") or shutil.which("luac5.1"), "needs a Lua compiler")
    def test_the_controls_script_parses(self):
        tool = shutil.which("luac") or shutil.which("luac5.1")
        args = [tool, "-p", str(self.LUA)] if tool else [shutil.which("luajit"), "-bl", str(self.LUA)]
        r = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class SmoothVideoTests(unittest.TestCase):
    def test_mpv_uses_opengl_and_light_scaling_on_the_pi(self):
        conf = (SETUP.parent / "config/mpv/mpv.conf").read_text(encoding="utf-8").splitlines()
        for line in ("gpu-api=opengl", "scale=bilinear", "video-sync=audio", "framedrop=vo", "sid=no"):
            self.assertIn(line, conf)
