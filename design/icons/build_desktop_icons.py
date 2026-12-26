#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""macOS / Windows icons of the desktop apps, from the SAME artwork as the phone apps.

    python3 design/icons/build_desktop_icons.py [--repo .] [--apps chat,brain,note,task] [--out DIR]

Input : design/icons/options/png/B-orb-<app>-dark.png (the owner's 1024x1024 tile, also read by the iOS generator).
Output: apps/eri-desktop/src-tauri/icons/<app>/  (32x32.png, 128x128.png, 128x128@2x.png, icon.png, icon.icns, icon.ico)
        apps/eri-desktop/ui/brand/<app>.png      (128 px, the squircle without shadow, for the app's own windows)
        --out DIR also writes <app>.iconset/ and <app>-1024.png (the master) for inspection.

macOS app icon conventions (Apple's template, 1024 canvas): the artwork is an 824x824 continuous-corner rounded square
(a superellipse, not a plain rounded rectangle) centred with 100 px of transparent margin, over a soft drop shadow
(about 28 px blur, 12 px down, black at 50 %), plus a 1 px light inner edge so the dark tile keeps its outline on a dark
Dock or wallpaper. The tile is already dark and opaque, so the icon reads the same in light and dark appearance.
Only Pillow is needed (no numpy, no SVG renderer).
"""
import argparse
import io
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

APPS = ("chat", "brain", "note", "task")
CANVAS = 1024
BODY = 824          # Apple's template: 100 px margin on each side
SQUIRCLE_N = 5.0    # exponent of |x|^n + |y|^n = 1; 5 is the usual match of Apple's continuous corner
SS = 4              # supersampling of the mask
ICNS_SIZES = (16, 32, 64, 128, 256, 512, 1024)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def squircle_mask(size, n=SQUIRCLE_N):
    big = size * SS
    r = big / 2
    pts = []
    steps = 720
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        x = r + r * math.copysign(abs(c) ** (2 / n), c)
        y = r + r * math.copysign(abs(s) ** (2 / n), s)
        pts.append((x, y))
    m = Image.new("L", (big, big), 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m.resize((size, size), Image.LANCZOS)


def body(tile, size):
    """The squircle with the artwork and the light inner edge, `size` px square."""
    art = tile.convert("RGBA").resize((size, size), Image.LANCZOS)
    mask = squircle_mask(size)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(art, (0, 0), mask)
    # 1 px (at 1024) light edge, drawn inside the shape: mask minus the mask eroded a little
    edge_w = max(1, round(size / 820))
    inner = mask.filter(ImageFilter.MinFilter(2 * edge_w + 1))
    edge = ImageChops.subtract(mask, inner)
    light = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    light.putalpha(edge.point(lambda v: int(v * 0.16)))
    return Image.alpha_composite(out, light)


def master(tile):
    """1024 canvas: shadow + body, the macOS template."""
    b = body(tile, BODY)
    canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    a = squircle_mask(BODY).point(lambda v: int(v * 0.5))
    layer = Image.new("L", (CANVAS, CANVAS), 0)
    layer.paste(a, ((CANVAS - BODY) // 2, (CANVAS - BODY) // 2 + 12))
    layer = layer.filter(ImageFilter.GaussianBlur(14))  # sigma 14 ~ a 28 px blur
    shadow.putalpha(layer)
    canvas = Image.alpha_composite(canvas, shadow)
    canvas.paste(b, ((CANVAS - BODY) // 2, (CANVAS - BODY) // 2), b)
    return canvas


def flat(tile):
    """Windows / in-app: the squircle fills the canvas, no margin, no shadow."""
    return body(tile, CANVAS)


def png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def icns(m):
    """A real .icns: PNG payloads for 16..512 and their @2x (ic04..ic14 family) written by hand, so it does not depend on
    Pillow's writer (which skips the @2x entries)."""
    # type, pixel size  (modern PNG-based types)
    entries = [(b"icp4", 16), (b"icp5", 32), (b"icp6", 64), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024),
               (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512)]
    body_ = b""
    for typ, px in entries:
        data = png_bytes(m.resize((px, px), Image.LANCZOS))
        body_ += typ + (len(data) + 8).to_bytes(4, "big") + data
    return b"icns" + (len(body_) + 8).to_bytes(4, "big") + body_


def build(repo, app, out):
    src = os.path.join(repo, "design/icons/options/png", f"B-orb-{app}-dark.png")
    tile = Image.open(src).convert("RGBA")
    if tile.size != (CANVAS, CANVAS):
        raise SystemExit(f"{src}: expected 1024x1024, got {tile.size}")
    m = master(tile)
    icons = os.path.join(repo, "apps/eri-desktop/src-tauri/icons", app)
    os.makedirs(icons, exist_ok=True)
    for name, px in (("32x32.png", 32), ("128x128.png", 128), ("128x128@2x.png", 256), ("icon.png", 512)):
        m.resize((px, px), Image.LANCZOS).save(os.path.join(icons, name), optimize=True)
    with open(os.path.join(icons, "icon.icns"), "wb") as f:
        f.write(icns(m))
    fl = flat(tile)
    fl.save(os.path.join(icons, "icon.ico"), sizes=[(s, s) for s in ICO_SIZES])
    brand = os.path.join(repo, "apps/eri-desktop/ui/brand")
    os.makedirs(brand, exist_ok=True)
    body(tile, 256).save(os.path.join(brand, f"{app}.png"), optimize=True)
    if out:
        os.makedirs(out, exist_ok=True)
        m.save(os.path.join(out, f"{app}-1024.png"))
        iset = os.path.join(out, f"{app}.iconset")
        os.makedirs(iset, exist_ok=True)
        for base in (16, 32, 128, 256, 512):
            m.resize((base, base), Image.LANCZOS).save(os.path.join(iset, f"icon_{base}x{base}.png"))
            m.resize((base * 2, base * 2), Image.LANCZOS).save(os.path.join(iset, f"icon_{base}x{base}@2x.png"))
    print("ok", app)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    ap.add_argument("--apps", default=",".join(APPS))
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    for app in a.apps.split(","):
        if app not in APPS:
            raise SystemExit(f"unknown app {app}")
        build(os.path.abspath(a.repo), app, a.out)


if __name__ == "__main__":
    main()
