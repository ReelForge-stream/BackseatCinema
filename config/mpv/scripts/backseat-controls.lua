-- Backseat Cinema: big touch controls drawn over the show (the "Player controls" mockup).
--
-- Tap the show: the buttons come up, and hide again after 5 seconds (they stay while paused).
-- Top: Exit (asks "Stop the show?" first, so a bump can't end it), the show's name, the sun (screen brightness:
-- each tap is the next of 5 steps), Episodes.
-- Middle: back 10 s, play/pause, forward 10 s. Bottom: the timeline (tap to jump), volume, next episode.
-- Leaving (Exit or Episodes, then Stop) quits mpv: the picker underneath is still on the show's episodes,
-- and the app saves where the kid was.
--
-- The app writes what's playing to a JSON file and passes it as --script-opts=backseat-now=<file>:
--   {"items": [{"path": "/srv/.../id.mp4", "title": "Rocket Pups", "subtitle": "Episode 4 · Lost on..."}]}
-- Installed by setup.sh to ~backseat/.config/mpv/scripts/.

local mp = require "mp"
local utils = require "mp.utils"
local assdraw = require "mp.assdraw"

local HIDE_AFTER = 5     -- seconds without a tap
local H = 720            -- drawn as 720 tall; the width follows the screen (1280 on 16:9)

-- Colours (ASS wants BBGGRR)
local function c(hex) return hex:sub(5, 6) .. hex:sub(3, 4) .. hex:sub(1, 2) end
local NAVY, PANEL, BAR, TRACK = c("0B0D26"), c("232766"), c("3A3F8F"), c("3A3F8F")
local WHITE, YELLOW, BLUE, RED, GREEN, MUTED, DARK = c("FFFFFF"), c("FFC83D"), c("4CC2FF"), c("FF6B6B"), c("3DDC97"), c("C9CCF2"), c("14163A")

local state = { shown = true, confirm = false, hint = false, hinted = false }

-- Screen brightness. The app passes the step, how dark to draw over the show (only when the screen can't dim
-- itself: mode "software"), and its address; a tap on the sun asks the app for the next step, and the app answers
-- with a script-message (backseat-dim <dim> <level>).
local SOFT_DIM = { 0.6, 0.45, 0.3, 0.15, 0 }
local bright = {
  level = tonumber(mp.get_opt("backseat-level") or "") or 5,
  dim = tonumber(mp.get_opt("backseat-dim") or "") or 0,
  mode = mp.get_opt("backseat-mode") or "software",
  api = mp.get_opt("backseat-api"),
  toast_until = 0,
}
local dimmer = mp.create_osd_overlay("ass-events")
local items = {}
local buttons = {}
local overlay = mp.create_osd_overlay("ass-events")
overlay.z = 10 -- the buttons, over the dark layer
local hide_timer, hint_timer, tick
local last_toggle = 0

-- ---------- what's playing ----------
local function load_now()
  local file = mp.get_opt("backseat-now")
  if not file then return end
  local f = io.open(file, "r")
  if not f then return end
  local data = utils.parse_json(f:read("*a") or "")
  f:close()
  if type(data) == "table" and type(data.items) == "table" then items = data.items end
end

local function info_for(path)
  for _, it in ipairs(items) do
    if it.path == path then return it end
  end
  return nil
end

local function current()
  local path = mp.get_property("path") or ""
  local it = info_for(path)
  return {
    title = (it and it.title) or mp.get_property("media-title") or "",
    subtitle = (it and it.subtitle) or "",
    episode = it ~= nil and (it.subtitle or "") ~= "",
  }
end

local function next_item()
  local pos = mp.get_property_number("playlist-pos", -1)
  local count = mp.get_property_number("playlist-count", 0)
  if pos < 0 or pos + 1 >= count then return nil end
  local path = mp.get_property("playlist/" .. (pos + 1) .. "/filename") or ""
  local it = info_for(path)
  local sub = (it and it.subtitle) or ""
  -- "Episode 5 · Planet Puppy Park": the number goes on the small line, the name below it.
  local num, name = sub:match("^(.-) · (.+)$")
  if num then return { top = "NEXT · " .. num:upper(), label = name } end
  return { top = "NEXT EPISODE", label = sub ~= "" and sub or (it and it.title) or "The next one" }
end

-- ---------- drawing ----------
local function clean(s, max)
  s = tostring(s or ""):gsub("[{}\\\n\r]", "")
  if max and #s > max then
    -- don't cut a UTF-8 character in half
    local cut = max
    while cut > 0 and s:byte(cut + 1) and s:byte(cut + 1) >= 0x80 and s:byte(cut + 1) < 0xC0 do cut = cut - 1 end
    s = s:sub(1, cut) .. "…"
  end
  return s
end

local function clock(t)
  t = math.max(0, math.floor(t or 0))
  local h, m, s = math.floor(t / 3600), math.floor(t % 3600 / 60), t % 60
  if h > 0 then return string.format("%d:%02d:%02d", h, m, s) end
  return string.format("%d:%02d", m, s)
end

local Draw = {}
Draw.__index = Draw

function Draw.new() return setmetatable({ a = assdraw.ass_new() }, Draw) end

-- A filled shape. alpha: 0 = solid, 255 = invisible.
function Draw:shape(color, alpha, path)
  self.a:new_event()
  self.a:append(string.format("{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H%s&\\1a&H%02X&\\p1}%s{\\p0}", color, alpha or 0, path))
end

local function rrect_path(x, y, w, h, r)
  r = math.min(r, w / 2, h / 2)
  local k = r * 0.4477 -- bezier handle for a quarter circle
  local x2, y2 = x + w, y + h
  return string.format(
    "m %.0f %.0f l %.0f %.0f b %.0f %.0f %.0f %.0f %.0f %.0f l %.0f %.0f b %.0f %.0f %.0f %.0f %.0f %.0f l %.0f %.0f b %.0f %.0f %.0f %.0f %.0f %.0f l %.0f %.0f b %.0f %.0f %.0f %.0f %.0f %.0f",
    x + r, y, x2 - r, y, x2 - k, y, x2, y + k, x2, y + r, x2, y2 - r, x2, y2 - k, x2 - k, y2, x2 - r, y2,
    x + r, y2, x + k, y2, x, y2 - k, x, y2 - r, x, y + r, x, y + k, x + k, y, x + r, y)
end

function Draw:rrect(x, y, w, h, r, color, alpha) self:shape(color, alpha, rrect_path(x, y, w, h, r)) end

function Draw:circle(cx, cy, r, color, alpha) self:rrect(cx - r, cy - r, r * 2, r * 2, r, color, alpha) end

-- Text. an: 4 = left middle, 5 = centre, 6 = right middle.
function Draw:text(x, y, an, size, color, s, bold)
  self.a:new_event()
  self.a:append(string.format("{\\an%d\\pos(%.0f,%.0f)\\fs%d\\b%d\\bord0\\shad0\\1c&H%s&}%s", an, x, y, size, bold == false and 0 or 1, color, s))
end

-- A thick line (for the ✕ and the arrows), as a filled quad.
function Draw:line(x1, y1, x2, y2, width, color)
  local dx, dy = x2 - x1, y2 - y1
  local len = math.sqrt(dx * dx + dy * dy)
  local nx, ny = -dy / len * width / 2, dx / len * width / 2
  self:shape(color, 0, string.format("m %.0f %.0f l %.0f %.0f l %.0f %.0f l %.0f %.0f", x1 + nx, y1 + ny, x2 + nx, y2 + ny, x2 - nx, y2 - ny, x1 - nx, y1 - ny))
  self:circle(x1, y1, width / 2, color)
  self:circle(x2, y2, width / 2, color)
end

function Draw:cross(cx, cy, size, width, color)
  self:line(cx - size, cy - size, cx + size, cy + size, width, color)
  self:line(cx + size, cy - size, cx - size, cy + size, width, color)
end

local function button(x, y, w, h, action)
  table.insert(buttons, { x = x, y = y, w = w, h = h, action = action })
end

local function width()
  local dims = mp.get_property_native("osd-dimensions") or {}
  if (dims.w or 0) > 0 and (dims.h or 0) > 0 then return math.floor(H * dims.w / dims.h) end
  return 1280
end

local render -- forward

-- ---------- screen brightness ----------
local function draw_dim()
  if bright.dim > 0.01 then
    local W = width()
    local a = assdraw.ass_new()
    a:new_event()
    a:append(string.format("{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H000000&\\1a&H%02X&\\p1}m 0 0 l %d 0 l %d %d l 0 %d{\\p0}",
      math.floor(255 * (1 - math.min(0.9, bright.dim)) + 0.5), W, W, H, H))
    dimmer.res_x, dimmer.res_y = W, H
    dimmer.data = a.text
    dimmer:update()
  else
    dimmer:remove()
  end
end

local function set_brightness(level)
  bright.level = level
  if bright.mode == "software" then bright.dim = SOFT_DIM[level] or 0 end
  bright.toast_until = mp.get_time() + 2.5
  draw_dim()
  if bright.api then
    mp.command_native_async({
      name = "subprocess", playback_only = false, capture_stdout = true,
      args = { "curl", "-s", "-m", "8", "-X", "POST", "-H", "Content-Type: application/json",
               "-d", string.format('{"level": %d}', level), bright.api .. "/api/display" },
    }, function() end)
  end
end

mp.register_script_message("backseat-dim", function(dim, level)
  bright.dim = tonumber(dim) or bright.dim
  bright.level = tonumber(level) or bright.level
  draw_dim()
  render()
end)

local function draw_controls(d, W)
  local now = current()
  local paused = mp.get_property_bool("pause", false)
  local PANEL_ALPHA = 0x2E -- 82% opaque

  -- Top bar: Exit, what's on, Episodes
  d:rrect(0, 0, W, 120, 0, NAVY, PANEL_ALPHA)
  d:rrect(28, 20, 182, 80, 40, WHITE)
  d:circle(70, 60, 28, RED)
  d:cross(70, 60, 10, 6, WHITE)
  d:text(112, 60, 4, 32, DARK, "Exit")
  button(28, 20, 182, 80, function() state.confirm = true; mp.set_property_bool("pause", true) end)

  local right = W - 28
  if now.episode then
    d:rrect(right - 196, 28, 196, 64, 32, PANEL)
    d:text(right - 98, 60, 5, 22, WHITE, "Episodes")
    button(right - 196, 28, 196, 64, function() state.confirm = true; mp.set_property_bool("pause", true) end)
    right = right - 220
  end
  -- The sun: the next brightness step
  local sx = right - 32
  d:circle(sx, 60, 32, PANEL)
  d:circle(sx, 60, 9, YELLOW)
  for i = 0, 7 do
    local a = i * math.pi / 4
    d:line(sx + math.cos(a) * 15, 60 + math.sin(a) * 15, sx + math.cos(a) * 20, 60 + math.sin(a) * 20, 4, YELLOW)
  end
  button(sx - 32, 28, 64, 64, function() set_brightness(bright.level % 5 + 1) end)
  right = right - 88

  local chars = math.max(12, math.floor((right - 236) / 16))
  if now.subtitle ~= "" then
    d:text(236, 44, 4, 32, WHITE, clean(now.title, chars))
    d:text(236, 84, 4, 21, MUTED, clean(now.subtitle, math.floor(chars * 1.4)))
  else
    d:text(236, 60, 4, 32, WHITE, clean(now.title, chars))
  end

  -- Middle: back 10, play/pause, forward 10
  local cx, cy = W / 2, 326
  d:circle(cx, cy, 78, YELLOW)
  if paused then
    d:shape(DARK, 0, string.format("m %.0f %.0f l %.0f %.0f l %.0f %.0f", cx - 22, cy - 38, cx + 40, cy, cx - 22, cy + 38))
  else
    d:rrect(cx - 30, cy - 36, 20, 72, 6, DARK)
    d:rrect(cx + 10, cy - 36, 20, 72, 6, DARK)
  end
  button(cx - 78, cy - 78, 156, 156, function() mp.commandv("cycle", "pause") end)

  for _, side in ipairs({ -1, 1 }) do
    local bx = cx + side * 206
    d:circle(bx, cy, 56, NAVY, PANEL_ALPHA)
    -- a curved arrow made of two chevrons, and "10"
    d:line(bx - side * 14, cy - 22, bx + side * 4, cy - 8, 6, WHITE)
    d:line(bx + side * 4, cy - 8, bx - side * 14, cy + 6, 6, WHITE)
    d:line(bx + side * 2, cy - 22, bx + side * 20, cy - 8, 6, WHITE)
    d:line(bx + side * 20, cy - 8, bx + side * 2, cy + 6, 6, WHITE)
    d:text(bx, cy + 30, 5, 20, WHITE, "10")
    button(bx - 56, cy - 56, 112, 112, function() mp.commandv("seek", tostring(side * 10), "relative") end)
  end

  -- Bottom bar: timeline, volume, next episode
  d:rrect(0, 524, W, 196, 0, NAVY, PANEL_ALPHA)
  local pos = mp.get_property_number("time-pos", 0) or 0
  local dur = mp.get_property_number("duration", 0) or 0
  local frac = dur > 0 and math.min(1, math.max(0, pos / dur)) or 0
  d:text(32, 564, 4, 21, WHITE, clock(pos))
  d:text(W - 32, 564, 6, 21, WHITE, clock(dur))
  local tx, tw = 116, W - 232
  d:rrect(tx, 556, tw, 16, 8, TRACK)
  if frac > 0 then d:rrect(tx, 556, math.max(16, tw * frac), 16, 8, YELLOW) end
  d:circle(tx + tw * frac, 564, 20, WHITE)
  button(tx - 20, 532, tw + 40, 64, function(x)
    if dur > 0 then mp.commandv("seek", tostring(math.max(0, math.min(1, (x - tx) / tw)) * 100), "absolute-percent") end
  end)

  local vy = 652
  d:circle(70, vy, 38, PANEL)
  d:line(54, vy, 86, vy, 6, WHITE)
  button(32, vy - 38, 76, 76, function() mp.commandv("add", "volume", "-12.5") end)
  local vol = mp.get_property_number("volume", 100) or 100
  local lit = math.floor(vol / 12.5 + 0.5)
  for i = 0, 7 do
    local h = 16 + i * 4
    d:rrect(124 + i * 22, vy + 24 - h, 16, h, 4, i < lit and GREEN or BAR)
  end
  local px = 124 + 8 * 22 + 8 + 38
  d:circle(px, vy, 38, PANEL)
  d:line(px - 16, vy, px + 16, vy, 6, WHITE)
  d:line(px, vy - 16, px, vy + 16, 6, WHITE)
  button(px - 38, vy - 38, 76, 76, function() mp.commandv("add", "volume", "12.5") end)

  local nxt = next_item()
  if nxt then
    local nw = 340
    local nx = W - 32 - nw
    d:rrect(nx, vy - 38, nw, 76, 38, BLUE)
    d:circle(nx + 38, vy, 26, WHITE)
    d:shape(DARK, 0, string.format("m %.0f %.0f l %.0f %.0f l %.0f %.0f", nx + 30, vy - 13, nx + 46, vy, nx + 30, vy + 13))
    d:rrect(nx + 46, vy - 13, 5, 26, 1, DARK)
    d:text(nx + 76, vy - 14, 4, 15, DARK, clean(nxt.top, 30))
    d:text(nx + 76, vy + 12, 4, 22, DARK, clean(nxt.label, 22))
    button(nx, vy - 38, nw, 76, function() mp.commandv("playlist-next", "force") end)
  end

  -- Just tapped the sun: which step it's on now
  if mp.get_time() < bright.toast_until then
    local bw = 360
    local bx = W / 2 - bw / 2
    d:rrect(bx, 140, bw, 72, 36, NAVY, 0x1A)
    d:text(bx + 32, 176, 4, 24, WHITE, "Brightness")
    for i = 1, 5 do
      d:circle(bx + 186 + (i - 1) * 32, 176, 11, i <= bright.level and YELLOW or BAR)
    end
  end
end

local function draw_confirm(d, W)
  d:rrect(0, 0, W, H, 0, NAVY, 0x47) -- 72% dark
  local cw, ch = 640, 300
  local x, y = W / 2 - cw / 2, H / 2 - ch / 2
  d:rrect(x, y, cw, ch, 36, WHITE)
  d:text(W / 2, y + 74, 5, 46, DARK, "Stop the show?")
  d:text(W / 2, y + 126, 5, 23, c("4A4E7A"), "It'll start right here next time.")
  -- Keep watching: the big, easy one
  local by = y + 176
  d:rrect(W / 2 - 316, by, 300, 88, 44, YELLOW)
  d:text(W / 2 - 166, by + 44, 5, 29, DARK, "Keep watching")
  button(W / 2 - 316, by, 300, 88, function()
    state.confirm = false
    state.shown = false
    mp.set_property_bool("pause", false)
  end)
  d:rrect(W / 2 + 16, by, 220, 88, 44, DARK)
  d:circle(W / 2 + 60, by + 44, 27, RED)
  d:cross(W / 2 + 60, by + 44, 9, 6, WHITE)
  d:text(W / 2 + 100, by + 44, 4, 29, WHITE, "Stop")
  button(W / 2 + 16, by, 220, 88, function() mp.command("quit") end)
  -- Everything else on the screen does nothing while it asks.
end

local function draw_hint(d, W)
  d:rrect(W / 2 - 160, 644, 320, 48, 24, NAVY, 0x66)
  d:text(W / 2, 668, 5, 19, WHITE, "Tap the show for buttons")
end

render = function()
  buttons = {}
  local W = width()
  local d = Draw.new()
  if state.confirm then
    draw_confirm(d, W)
  elseif state.shown then
    draw_controls(d, W)
  elseif state.hint then
    draw_hint(d, W)
  end
  overlay.res_x, overlay.res_y = W, H
  overlay.data = d.a.text
  overlay:update()
end

-- ---------- showing and hiding ----------
local function hide()
  if state.confirm or mp.get_property_bool("pause", false) then return end
  state.shown = false
  if not state.hinted then
    -- The first time they go away, say how to get them back.
    state.hinted, state.hint = true, true
    if hint_timer then hint_timer:kill() end
    hint_timer = mp.add_timeout(3, function() state.hint = false; render() end)
  end
  render()
end

local function touched()
  if hide_timer then hide_timer:kill() end
  hide_timer = mp.add_timeout(HIDE_AFTER, hide)
end

local function tap()
  local W = width()
  local dims = mp.get_property_native("osd-dimensions") or {}
  local mx, my = mp.get_mouse_pos()
  local x = (dims.w or 0) > 0 and mx * W / dims.w or mx
  local y = (dims.h or 0) > 0 and my * H / dims.h or my
  if state.shown or state.confirm then
    for i = #buttons, 1, -1 do
      local b = buttons[i]
      if x >= b.x and x <= b.x + b.w and y >= b.y and y <= b.y + b.h then
        b.action(x, y)
        touched()
        render()
        return
      end
    end
    if state.confirm then return end
    -- A tap on the show itself: put the buttons away (not straight after showing them: a double tap).
    if mp.get_time() - last_toggle < 0.4 then return end
    last_toggle = mp.get_time()
    state.shown = false
  else
    last_toggle = mp.get_time()
    state.shown, state.hint = true, false
    touched()
  end
  render()
end

mp.add_forced_key_binding("MBTN_LEFT", "backseat-tap", tap)
mp.add_forced_key_binding("MBTN_LEFT_DBL", "backseat-tap-double", function() end)

-- Keep the clock and the timeline moving while the buttons show.
tick = mp.add_periodic_timer(0.5, function() if state.shown then render() end end)

mp.observe_property("osd-dimensions", "native", function() draw_dim() end)

for _, prop in ipairs({ "pause", "volume", "playlist-pos", "osd-dimensions" }) do
  mp.observe_property(prop, "native", function()
    if prop == "pause" and not mp.get_property_bool("pause", false) and state.shown and not state.confirm then touched() end
    render()
  end)
end

mp.register_event("file-loaded", function()
  -- A new episode: show the buttons for a moment so they see what's on.
  state.shown, state.confirm = true, false
  touched()
  render()
end)

load_now()
draw_dim()
touched()
render()
