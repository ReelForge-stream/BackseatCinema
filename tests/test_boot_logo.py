"""The boot animation: every frame the Plymouth script asks for is there, and setup installs it."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEME = ROOT / "config/plymouth"


class BootLogoTests(unittest.TestCase):
    def test_every_frame_the_script_loads_exists(self):
        script = (THEME / "backseat.script").read_text(encoding="utf-8")
        intro = int(re.search(r"^INTRO = (\d+);", script, re.M).group(1))
        loop = int(re.search(r"^LOOP = (\d+);", script, re.M).group(1))
        frames = {p.name for p in (THEME / "backseat").glob("*.png")}
        expected = {f"intro-{i:03d}.png" for i in range(intro)} | {f"loop-{i:03d}.png" for i in range(loop)}
        self.assertEqual(frames, expected)
        self.assertIn("global.ticks = global.ticks + 1", script)  # a plain ticks++ in a function never moves on

    def test_theme_file_points_at_the_script(self):
        conf = (THEME / "backseat.plymouth").read_text(encoding="utf-8")
        self.assertIn("ModuleName=script", conf)
        self.assertIn("ScriptFile=/usr/share/plymouth/themes/backseat/backseat.script", conf)

    def test_setup_installs_it_and_the_kiosk_takes_over_smoothly(self):
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        for bit in ("apt-get install -y -qq plymouth", "update-initramfs -u", "logo.nologo", "disable_splash=1"):
            self.assertIn(bit, setup)
        unit = (ROOT / "systemd/backseat-kiosk.service").read_text(encoding="utf-8")
        self.assertIn("plymouth quit --retain-splash", unit)
        self.assertIn("Conflicts=plymouth-quit.service", unit)
