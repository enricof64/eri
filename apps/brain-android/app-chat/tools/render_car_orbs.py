#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Pre-renders the EriOrb v2 states for the car screen (SPEC §170).

A Car App Library template cannot animate and should not ship large bitmaps
over the binder at every state change, so ERI Chat in Android Auto shows one
PNG resource per orb state. This script draws them with the SAME recipe as
`OrbPainter` in core/designsystem (VoiceOrb.kt): halo, ambient rings, voice
ripples, thinking comets, a blob core with a conic amber→lilac→aqua fill,
inner plasma and a specular highlight; rose for errors. One frame per state,
with the motion table of `VoiceOrbMotion.look` (ORB.md) frozen at a
representative moment.

    python3 apps/brain-android/app-chat/tools/render_car_orbs.py

Writes app-chat/src/main/res/drawable-nodpi/car_orb_<state>.png (512 px, dark
background = transparent: Android Auto draws its own dark card behind).
Needs numpy and Pillow. Re-run it when the orb design changes.
"""
import math
import os

import numpy as np
from PIL import Image

AMBER = (0xF4, 0xB8, 0x60)
LILAC = (0xB3, 0xA6, 0xFF)
AQUA = (0x7F, 0xD6, 0xC8)
ROSE = (0xFF, 0x8A, 0x80)

# VoiceOrbMotion.look(mode): wobble, calm, think, error, glow — plus the level a
# frozen frame shows (the mic while listening, ERI's voice while speaking).
LOOKS = {
    "idle": dict(wobble=0.15, calm=0.025, think=0.0, error=0.0, glow=0.35, level=0.0, t=0.6, angle=20),
    "listening": dict(wobble=1.0, calm=0.035, think=0.0, error=0.0, glow=0.7, level=0.55, t=1.3, angle=75),
    "thinking": dict(wobble=0.1, calm=0.02, think=1.0, error=0.0, glow=0.6, level=0.0, t=2.1, angle=160),
    "speaking": dict(wobble=0.9, calm=0.04, think=0.0, error=0.0, glow=0.85, level=0.6, t=0.9, angle=250),
    "error": dict(wobble=0.0, calm=0.01, think=0.0, error=1.0, glow=0.45, level=0.0, t=0.0, angle=0),
}

OUT = 512
SS = 2  # supersampling
W = OUT * SS
CORE = 0.4  # OrbStyle.VoiceMode / Hero


def mix(a, b, t):
    t = min(max(t, 0.0), 1.0)
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


class Canvas:
    """Premultiplied RGBA float canvas, source-over compositing."""

    def __init__(self):
        self.rgb = np.zeros((W, W, 3), np.float64)
        self.a = np.zeros((W, W), np.float64)
        ys, xs = np.mgrid[0:W, 0:W]
        self.x = xs + 0.5
        self.y = ys + 0.5

    def over(self, color, alpha):
        """color: (3,) or (W,W,3) in 0..255; alpha: (W,W) 0..1."""
        c = np.asarray(color, np.float64) / 255.0
        alpha = np.clip(alpha, 0, 1)
        self.rgb = c * alpha[..., None] + self.rgb * (1 - alpha[..., None])
        self.a = alpha + self.a * (1 - alpha)

    def image(self):
        a = np.clip(self.a, 1e-6, 1)
        rgb = np.clip(self.rgb / a[..., None], 0, 1)
        out = np.dstack([rgb, self.a[..., None]])
        img = Image.fromarray((out * 255 + 0.5).astype(np.uint8), "RGBA")
        return img.resize((OUT, OUT), Image.LANCZOS)


def ring(cv, cx, cy, radius, width, color, alpha):
    d = np.abs(np.hypot(cv.x - cx, cv.y - cy) - radius)
    cv.over(color, alpha * np.clip(width / 2 + 0.75 * SS - d, 0, 1.5 * SS) / (1.5 * SS))


def render(name, lk):
    cv = Canvas()
    r = W / 2
    c = W / 2
    dp = W / 300.0  # the full-screen voice orb is 300 dp
    think, err, lv = lk["think"], lk["error"], lk["level"]
    halo_rgb = mix(mix(AMBER, LILAC, think), ROSE, err)
    energy = min(1.0, lk["glow"] * (0.45 + 0.55 * lv))
    dist = np.hypot(cv.x - c, cv.y - c) / r

    # 1. halo (radial: 1 → .35 at .55 → 0 at 1), dark-theme alpha
    a0 = 0.16 + 0.34 * energy
    prof = np.where(dist < 0.55, 1 - (1 - 0.35) * dist / 0.55, np.where(dist < 1, 0.35 * (1 - (dist - 0.55) / 0.45), 0))
    cv.over(halo_rgb, a0 * prof)

    # 2. ambient rings (not on error: the orb stands still)
    if err < 0.5:
        for ph in (0.22, 0.72):
            ring(cv, c, c, r * (0.42 + 0.56 * ph), 1.5 * dp, mix(AMBER, LILAC, ph), (1 - ph) * 0.35)

    # 3. voice ripples
    rip = lk["wobble"] * (0.2 + 0.8 * lv)
    if rip > 0.03 and lv > 0:
        for ph in (0.15, 0.6):
            ring(cv, c, c, r * (0.58 + 0.40 * ph), max(dp, r * 0.03), halo_rgb, (1 - ph) * 0.5 * rip)

    # 5. thinking comets: lilac and aqua, 180° apart, 100° tails
    if think > 0.01:
        o_r = r * 0.8
        width = max(1.5 * dp, r * 0.06)
        ang = (np.degrees(np.arctan2(cv.y - c, cv.x - c)) + 360) % 360
        d = np.abs(np.hypot(cv.x - c, cv.y - c) - o_r)
        band = np.clip(width / 2 + 0.75 * SS - d, 0, 1.5 * SS) / (1.5 * SS)
        orbit = lk["angle"]
        for k, col in enumerate((LILAC, AQUA)):
            start = (orbit + 180 * k) % 360
            rel = (ang - start) % 360
            tail = np.where(rel <= 100, (rel / 100.0), 0)  # brighter towards the head
            cv.over(col, think * band * tail)
        # round heads
        for k, col in enumerate((LILAC, AQUA)):
            a = math.radians((orbit + 180 * k + 100) % 360)
            hx, hy = c + o_r * math.cos(a), c + o_r * math.sin(a)
            hd = np.hypot(cv.x - hx, cv.y - hy)
            cv.over(col, think * np.clip(width / 2 + SS - hd, 0, SS) / SS)

    # 6. blob core: outline(θ) = 1 + deform·(.55 sin(3θ+1.7t) + .30 sin(5θ−2.3t+1.3) + .15 sin(7θ+3.1t+2.1))
    t = lk["t"]
    base = r * CORE * (1 + 0.12 * lv * lk["wobble"] - 0.07 * think)
    deform = lk["calm"] + lk["wobble"] * 0.17 * lv
    theta = np.arctan2(cv.y - c, cv.x - c)
    f = 1 + deform * (0.55 * np.sin(3 * theta + 1.7 * t) + 0.30 * np.sin(5 * theta - 2.3 * t + 1.3)
                      + 0.15 * np.sin(7 * theta + 3.1 * t + 2.1))
    rad = np.hypot(cv.x - c, cv.y - c)
    inside = np.clip((base * f - rad) / (1.0 * SS) + 0.5, 0, 1)

    # conic fill amber → lilac → aqua → amber, rotated by the frame's angle
    cols = [mix(AMBER, ROSE, err), mix(LILAC, ROSE, err), mix(AQUA, ROSE, err)]
    cols.append(cols[0])
    turn = ((theta - math.radians(lk["angle"])) / (2 * math.pi)) % 1.0
    seg = turn * 3
    i = np.clip(seg.astype(int), 0, 2)
    frac = (seg - i)[..., None]
    carr = np.array(cols, np.float64)
    core = carr[i] * (1 - frac) + carr[i + 1] * frac  # 0..255

    # 7. plasma: three soft blobs, screen blend, inside the core
    core01 = core / 255.0
    for k, src in enumerate((AMBER, LILAC, AQUA)):
        col = np.array(mix(src, ROSE, err)) / 255.0
        w = (0.9, -0.7, 0.55)[k]
        a = t * w * (1 + lv * 1.5) + k * 2.1
        px, py = c + base * 0.5 * math.cos(a), c + base * 0.5 * math.sin(a * 1.3)
        pd = np.hypot(cv.x - px, cv.y - py) / (base * 0.9)
        pa = (0.38 * np.clip(1 - pd, 0, 1))[..., None]
        screen = 1 - (1 - core01) * (1 - col)
        core01 = core01 + pa * (screen - core01)
    # 8. specular highlight
    sd = np.hypot(cv.x - (c - base * 0.3), cv.y - (c - base * 0.35)) / (base * 0.85)
    sa = (0.5 * np.clip(1 - sd, 0, 1))[..., None]
    core01 = core01 + sa * (1 - core01)
    cv.over(core01 * 255.0, inside)
    return cv.image()


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(here, "..", "src", "main", "res", "drawable-nodpi")
    os.makedirs(out_dir, exist_ok=True)
    for name, lk in LOOKS.items():
        img = render(name, lk)
        path = os.path.normpath(os.path.join(out_dir, f"car_orb_{name}.png"))
        img.save(path, optimize=True)
        print(path, os.path.getsize(path), "bytes")


if __name__ == "__main__":
    main()
