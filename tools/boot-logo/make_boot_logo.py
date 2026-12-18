#!/usr/bin/env python3
"""Renders the Backseat Cinema boot animation (a Plymouth theme) as PNG frames.

    pip install cairocffi        # plus the Fredoka and Nunito fonts installed for fontconfig
    python3 tools/boot-logo/make_boot_logo.py config/plymouth/backseat

Two parts, both W×H on the app's navy:
  intro-NNN.png  played once: circuit traces race in from the edges, a hexagon badge draws itself, the play button
                 pops, HUD rings spin up and BACKSEAT CINEMA glitches in under a scan line.
  loop-NNN.png   played over and over until the car screen's app takes over: the rings turn, pulses run along the
                 traces, the play button breathes and a loading bar sweeps. The last frame leads into the first.
"""

import math
import random
import sys
from pathlib import Path

import cairocffi as cairo

W, H = 960, 540
FPS = 30
INTRO = 66  # 2.2 s
LOOP = 48   # 1.6 s

BG = (0x14 / 255, 0x16 / 255, 0x3A / 255)


def rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


SKY, SUN, MINT, CORAL, WHITE, CARD, LINE = (rgb(x) for x in ("4cc2ff", "ffc83d", "3ddc97", "ff7a59", "ffffff", "1f2257", "3a3f8f"))

CX, CY = W / 2, 205  # the badge
HEX_R = 92


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease_out(x):
    x = clamp(x)
    return 1 - (1 - x) ** 3


def ease_back(x):
    x = clamp(x)
    c = 1.9
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


def span(t, a, b):
    """0 before a, 1 after b, linear between (t, a, b in seconds)."""
    return clamp((t - a) / (b - a))


# ---------- circuit traces: from the edges to the badge, with 45° bends ----------
def hex_point(i, r=HEX_R + 6):
    a = math.radians(60 * i)
    return CX + r * math.cos(a), CY + r * math.sin(a)


TRACES = []
for side in (-1, 1):
    x0 = CX + side * (W / 2 + 10)
    for k, (y, bend) in enumerate(((CY - 120, 170), (CY - 30, 120), (CY + 60, 150), (CY + 150, 200))):
        hx, hy = hex_point(0 if side > 0 else 3, HEX_R + 64)
        tx = CX + side * (HEX_R + 64 + 40 * k)
        pts = [(x0, y), (CX + side * (bend + 120), y), (tx, hy + (y - hy) * 0.35), (tx, hy + (y - hy) * 0.35)]
        end = (CX + side * (HEX_R + 64 + 40 * k), hy + (y - hy) * 0.35)
        TRACES.append([(x0, y), (CX + side * (bend + 120 + 30 * k), y), end])


def seg_lengths(pts):
    return [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def point_at(pts, f):
    """The point a fraction f along a polyline."""
    lens = seg_lengths(pts)
    total = sum(lens)
    d = clamp(f) * total
    for i, L in enumerate(lens):
        if d <= L or i == len(lens) - 1:
            u = 0 if L == 0 else d / L
            return pts[i][0] + (pts[i + 1][0] - pts[i][0]) * u, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * u
        d -= L
    return pts[-1]


def partial(pts, f):
    lens = seg_lengths(pts)
    total = sum(lens)
    d = clamp(f) * total
    out = [pts[0]]
    for i, L in enumerate(lens):
        if d >= L:
            out.append(pts[i + 1])
            d -= L
        else:
            u = 0 if L == 0 else d / L
            out.append((pts[i][0] + (pts[i + 1][0] - pts[i][0]) * u, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * u))
            break
    return out


def glow_path(c, draw, color, alpha=1.0, core=2.4, layers=((16, 0.05), (10, 0.08), (6, 0.16))):
    for w, a in layers:
        draw()
        c.set_source_rgba(*color, a * alpha)
        c.set_line_width(w)
        c.stroke()
    draw()
    c.set_source_rgba(*color, 0.95 * alpha)
    c.set_line_width(core)
    c.stroke()


def glow_dot(c, x, y, r, color, alpha=1.0):
    for rr, a in ((r * 4.5, 0.06), (r * 2.8, 0.14), (r * 1.7, 0.3)):
        c.arc(x, y, rr, 0, 2 * math.pi)
        c.set_source_rgba(*color, a * alpha)
        c.fill()
    c.arc(x, y, r, 0, 2 * math.pi)
    c.set_source_rgba(*WHITE, 0.95 * alpha)
    c.fill()


def poly(c, pts):
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)


def hexagon(c, r, rot=0.0):
    for i in range(6):
        a = math.radians(60 * i + 30 + rot)
        (c.move_to if i == 0 else c.line_to)(CX + r * math.cos(a), CY + r * math.sin(a))
    c.close_path()


def hex_partial(c, r, f):
    pts = [(CX + r * math.cos(math.radians(60 * i - 90)), CY + r * math.sin(math.radians(60 * i - 90))) for i in range(7)]
    poly(c, partial(pts, f))


# ---------- the pieces ----------
def grid(c, alpha):
    if alpha <= 0:
        return
    for gx in range(14, W, 28):
        for gy in range(14, H, 28):
            fall = clamp(1 - math.dist((gx, gy), (CX, CY)) / 620)
            c.rectangle(gx - 1, gy - 1, 2, 2)
            c.set_source_rgba(*SKY, 0.13 * alpha * (0.35 + 0.65 * fall))
            c.fill()


def traces(c, draw_f, alpha=1.0, pulse_phase=None):
    for i, pts in enumerate(TRACES):
        f = draw_f(i)
        if f <= 0:
            continue
        glow_path(c, lambda: poly(c, partial(pts, f)), SKY, 0.55 * alpha, core=2.0, layers=((8, 0.05), (4, 0.12)))
        # pads at both ends
        c.arc(*pts[0], 4, 0, 2 * math.pi)
        c.set_source_rgba(*SKY, 0.5 * alpha)
        c.fill()
        if f < 1:
            glow_dot(c, *point_at(pts, f), 3.2, SKY, alpha)  # the racing head
        else:
            x, y = pts[-1]
            c.arc(x, y, 5.5, 0, 2 * math.pi)
            c.set_source_rgba(*SKY, 0.9 * alpha)
            c.set_line_width(2)
            c.stroke()
        if pulse_phase is not None and f >= 1:
            p = (pulse_phase + i * 0.37) % 1.0  # each trace's pulse, offset, running inward
            glow_dot(c, *point_at(pts, p), 2.6, MINT if i % 2 else SKY, 0.9 * alpha * math.sin(math.pi * p))


def rings(c, appear, t):
    if appear <= 0:
        return
    s = 0.85 + 0.15 * ease_out(appear)
    a = ease_out(appear)
    # ticks
    for k in range(72):
        ang = math.radians(k * 5)
        r1, r2 = 128 * s, (136 if k % 6 else 142) * s
        c.move_to(CX + r1 * math.cos(ang), CY + r1 * math.sin(ang))
        c.line_to(CX + r2 * math.cos(ang), CY + r2 * math.sin(ang))
        c.set_source_rgba(*LINE, 0.9 * a)
        c.set_line_width(1.4)
        c.stroke()
    # dashed ring, clockwise: 24 dashes, a full loop turns it 2 dashes (seamless)
    rot1 = t * (30 / (LOOP / FPS))
    for k in range(24):
        a0 = math.radians(k * 15 + rot1)
        c.arc(CX, CY, 152 * s, a0, a0 + math.radians(9))
        c.set_source_rgba(*SKY, 0.75 * a)
        c.set_line_width(3)
        c.stroke()
    # three long arcs, the other way: 120° per loop (seamless)
    rot2 = -t * (120 / (LOOP / FPS))
    for k in range(3):
        a0 = math.radians(k * 120 + rot2)
        glow_path(c, lambda: (c.new_sub_path(), c.arc(CX, CY, 170 * s, a0, a0 + math.radians(70))), SUN if k == 0 else SKY, 0.8 * a, core=2.2, layers=((8, 0.06),))


def badge(c, draw_f, fill_a, play_s, breathe=0.0):
    if fill_a > 0:
        hexagon(c, HEX_R)
        c.set_source_rgba(*CARD, fill_a)
        c.fill()
        hexagon(c, HEX_R - 12)
        c.set_source_rgba(*LINE, 0.5 * fill_a)
        c.set_line_width(1.5)
        c.stroke()
    if draw_f > 0:
        glow_path(c, lambda: hex_partial(c, HEX_R, draw_f), SKY, 1.0, core=3.2)
    if play_s > 0:
        r = 46 * play_s
        tri = lambda: (c.move_to(CX - r * 0.42, CY - r * 0.62), c.line_to(CX + r * 0.68, CY), c.line_to(CX - r * 0.42, CY + r * 0.62), c.close_path())
        for w, a in ((26, 0.05 + 0.03 * breathe), (16, 0.09 + 0.05 * breathe), (8, 0.18)):
            tri()
            c.set_source_rgba(*SUN, a)
            c.set_line_width(w)
            c.set_line_join(cairo.LINE_JOIN_ROUND)
            c.stroke()
        tri()
        c.set_source_rgb(*SUN)
        c.fill()


WORD = [("BACKSEAT", WHITE), (" ", WHITE), ("CINEMA", SKY)]


def wordmark(c, reveal, glitch_t, seed):
    """reveal 0..1 brings letters in left to right; glitch_t 0..1 is how much RGB split is left."""
    if reveal <= 0:
        return
    c.select_font_face("Fredoka", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(62)
    track = 7
    text = "".join(w for w, _ in WORD)
    widths = [c.text_extents(ch)[4] + track for ch in text]
    total = sum(widths) - track
    x = CX - total / 2
    y = 400
    rnd = random.Random(seed)
    colors = [col for w, col in WORD for _ in w]
    n = len(text)
    for i, ch in enumerate(text):
        appear = clamp(reveal * (n + 3) - i)
        if appear > 0 and ch != " ":
            jx = (rnd.random() - 0.5) * 14 * (1 - appear) + (rnd.random() - 0.5) * 6 * glitch_t
            jy = (rnd.random() - 0.5) * 4 * glitch_t
            split = 7 * max(glitch_t, 1 - appear)
            for dx, col, a in ((-split, CORAL, 0.55), (split, SKY, 0.55)):
                if split > 0.4:
                    c.move_to(x + jx + dx, y + jy)
                    c.set_source_rgba(*col, a * appear)
                    c.show_text(ch)
            c.move_to(x + jx, y + jy)
            c.set_source_rgba(*colors[i], appear)
            c.show_text(ch)
        x += widths[i]


def scanline(c, f, alpha=1.0):
    if not 0 < f < 1:
        return
    y = 330 + f * 110
    g = cairo.LinearGradient(0, y - 22, 0, y + 22)
    g.add_color_stop_rgba(0, *SKY, 0)
    g.add_color_stop_rgba(0.5, *SKY, 0.35 * alpha)
    g.add_color_stop_rgba(1, *SKY, 0)
    c.rectangle(CX - 330, y - 22, 660, 44)
    c.set_source(g)
    c.fill()
    c.rectangle(CX - 330, y - 1, 660, 2)
    c.set_source_rgba(*WHITE, 0.6 * alpha)
    c.fill()


def tagline(c, a, cursor_on):
    if a <= 0:
        return
    c.select_font_face("Nunito", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(15)
    s = "S Y S T E M   O N L I N E"
    e = c.text_extents(s)[4]
    c.move_to(CX - e / 2, 438)
    c.set_source_rgba(*MINT, 0.85 * a)
    c.show_text(s)
    if cursor_on:
        c.rectangle(CX + e / 2 + 6, 427, 9, 13)
        c.fill()


def loader(c, a, phase):
    if a <= 0:
        return
    bw, bh, by = 300, 6, 470
    c.new_path()
    rr(c, CX - bw / 2, by, bw, bh, 3)
    c.set_source_rgba(*CARD, a)
    c.fill()
    seg = 90
    x = CX - bw / 2 - seg + (bw + seg) * phase
    c.save()
    rr(c, CX - bw / 2, by, bw, bh, 3)
    c.clip()
    g = cairo.LinearGradient(x, 0, x + seg, 0)
    g.add_color_stop_rgba(0, *SUN, 0)
    g.add_color_stop_rgba(0.7, *SUN, a)
    g.add_color_stop_rgba(1, *WHITE, a)
    c.rectangle(x, by, seg, bh)
    c.set_source(g)
    c.fill()
    c.restore()


def rr(c, x, y, w, h, r):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


# ---------- frames ----------
def new():
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(*BG)
    c.paint()
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    return s, c


def intro_frame(n):
    t = n / FPS
    s, c = new()
    grid(c, span(t, 0.0, 0.5))
    traces(c, lambda i: ease_out(span(t, 0.05 + 0.05 * (i % 4), 0.75 + 0.05 * (i % 4))))
    rings(c, span(t, 0.95, 1.45), max(0.0, t - 0.95))
    badge(c, ease_out(span(t, 0.45, 1.05)), 0.95 * span(t, 0.9, 1.2), ease_back(span(t, 1.0, 1.35)))
    if 0.98 < t < 1.12:  # a flash as the badge closes
        c.arc(CX, CY, 130, 0, 2 * math.pi)
        c.set_source_rgba(*WHITE, 0.18 * (1 - span(t, 0.98, 1.12)))
        c.fill()
    reveal = span(t, 1.25, 1.85)
    wordmark(c, reveal, 1 - span(t, 1.6, 2.15), seed=n)
    scanline(c, span(t, 1.25, 2.0))
    tagline(c, span(t, 1.85, 2.15), True)
    loader(c, span(t, 1.95, 2.2), 0.0)
    return s


def loop_frame(n):
    p = n / LOOP  # 0..1, seamless
    t = n / FPS
    s, c = new()
    grid(c, 1.0)
    traces(c, lambda i: 1.0, pulse_phase=p)
    # Picks up exactly where the intro's last frame leaves the rings (they started turning at 0.95 s).
    rings(c, 1.0, INTRO / FPS - 0.95 + t)
    breathe = 0.5 - 0.5 * math.cos(2 * math.pi * p)  # 0 at the seam, like the intro's end
    badge(c, 1.0, 0.95, 1.0 + 0.03 * breathe, breathe)
    # a little glitch flicker in the second half of each loop
    g = 0.35 if 0.62 < p < 0.66 else 0.0
    wordmark(c, 1.0, g, seed=7)
    tagline(c, 1.0, p < 0.5)
    loader(c, 1.0, p)
    return s


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for f in list(out.glob("intro-*.png")) + list(out.glob("loop-*.png")):
        f.unlink()
    for n in range(INTRO):
        intro_frame(n).write_to_png(str(out / f"intro-{n:03d}.png"))
    for n in range(LOOP):
        loop_frame(n).write_to_png(str(out / f"loop-{n:03d}.png"))
    print(f"{INTRO} intro + {LOOP} loop frames, {W}x{H}, in {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "config/plymouth/backseat"))
