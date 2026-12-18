"""The transmitters stay awake: WirePlumber never closes their outputs, USB power saving never switches them off."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class AwakeTests(unittest.TestCase):
    def test_wireplumber_keeps_usb_outputs_open_in_both_versions(self):
        conf = (ROOT / "config/wireplumber/51-backseat-awake.conf").read_text(encoding="utf-8")
        lua = (ROOT / "config/wireplumber/51-backseat-awake.lua").read_text(encoding="utf-8")
        self.assertIn('node.name = "~alsa_output.usb-.*"', conf)
        self.assertRegex(conf, r"session\.suspend-timeout-seconds = 0")
        self.assertIn('"alsa_output.usb-*"', lua)
        self.assertIn('["session.suspend-timeout-seconds"] = 0', lua)
        # Same node names the combined headphones output picks up.
        self.assertIn("~alsa_output.usb-.*", (ROOT / "config/pipewire/backseat-headphones.conf").read_text(encoding="utf-8"))

    def test_udev_keeps_usb_sound_cards_on_and_setup_installs_it_all(self):
        rule = (ROOT / "config/udev/50-backseat-usb-audio.rules").read_text(encoding="utf-8")
        self.assertRegex(rule, r'ATTR\{bInterfaceClass\}=="01".*power/control')
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        for name in ("51-backseat-awake.conf", "51-backseat-awake.lua", "50-backseat-usb-audio.rules"):
            self.assertTrue(re.search(rf"install .*{re.escape(name)}", setup), name)


if __name__ == "__main__":
    unittest.main()
