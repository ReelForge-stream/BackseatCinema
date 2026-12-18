-- Backseat Cinema (WirePlumber 0.4, Raspberry Pi OS Bookworm): the same as 51-backseat-awake.conf.
-- Never close the Bluetooth transmitters' outputs when nothing plays, so they get silence and stay awake.
-- Installed by setup.sh to ~backseat/.config/wireplumber/main.lua.d/
table.insert(alsa_monitor.rules, {
  matches = { { { "node.name", "matches", "alsa_output.usb-*" } } },
  apply_properties = {
    ["session.suspend-timeout-seconds"] = 0,
    ["node.pause-on-idle"] = false,
  },
})
