#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Build the ERI app icons from the owner's 1024x1024 artwork.

The artwork is a finished "app tile" (dark background, rounded square, glyph
inside). Used as-is as an adaptive-icon foreground it would look like a tile
inside a tile, so this script takes it apart:

  * background  - the tile's own colour/gradient, sampled from the artwork
                  (a plane fit -> linear-gradient vector drawable)
  * foreground  - the glyph alone, extracted with colour-to-alpha against the
                  sampled background, centred in the 66dp safe zone of the
                  108dp adaptive canvas, transparent around it
  * monochrome  - single-colour glyph for Android 13+ themed icons
  * ic_stat_*   - white notification silhouette (24dp)
  * web/PWA icons and a 512px store-style render

Usage (Pillow + numpy + scipy):
    python design/icons/legacy-v1/build_icons.py --src design/icons/legacy-v1/source --repo . [--previews DIR]
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

DENSITIES = {"mdpi": 1.0, "hdpi": 1.5, "xhdpi": 2.0, "xxhdpi": 3.0, "xxxhdpi": 4.0}

# Tile box in the 1024px artwork (x0, y0, x1, y1), measured by hand, and the
# Android module / notification icon that uses it.
APPS = {
    "second-brain": dict(tile=(105, 100, 918, 918), module="androidApp", stat="ic_stat_brain"),
    "eri-chat": dict(tile=(170, 168, 855, 852), module="app-chat", stat="ic_stat_chat"),
    # v2 artwork (outlined notebook on a dark tile), preferred by the owner over
    # the first pastel-tile version (kept in source/ for reference).
    "eri-note": dict(tile=(205, 205, 815, 815), module="app-notes", stat=None, file="eri-note-v2",
                     inset=48),  # skip the tile's lit bevel
    "eri-task": dict(tile=(213, 213, 810, 808), module="app-tasks", stat="ic_stat_task"),
}
GLOW_FLOOR = 0.06       # alpha below this is JPEG noise / tile sheen -> dropped


def rounded_mask(h, w, box, radius, inset):
    m = Image.new("L", (w, h), 0)
    x0, y0, x1, y1 = box
    ImageDraw.Draw(m).rounded_rectangle(
        (x0 + inset, y0 + inset, x1 - inset, y1 - inset), radius=max(radius - inset, 4), fill=255)
    return np.asarray(m) > 127


def poly_terms(x, y, order):
    t = [np.ones_like(x)]
    for o in range(1, order + 1):
        for i in range(o + 1):
            t.append(x ** (o - i) * y ** i)
    return np.stack(t, -1)


def fit_surface(img, sel, order):
    """Least-squares polynomial surface per channel over the pixels in sel."""
    ys, xs = np.nonzero(sel)
    xs = xs / 1024.0
    ys = ys / 1024.0
    A = poly_terms(xs, ys, order)
    coef, *_ = np.linalg.lstsq(A, img[sel], rcond=None)
    return coef


def eval_surface(coef, xs, ys, order):
    return poly_terms(xs / 1024.0, ys / 1024.0, order) @ coef


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


class Icon:
    """Decomposed icon: premultiplied foreground, background function, monochrome."""

    def __init__(self, name, path):
        self.name = name
        cfg = APPS[name]
        self.cfg = cfg
        img = np.asarray(Image.open(path).convert("RGB")).astype(np.float64)
        h, w, _ = img.shape
        x0, y0, x1, y1 = cfg["tile"]
        radius = int(0.2 * (x1 - x0))
        inset = cfg.get("inset", 28)
        inner = rounded_mask(h, w, cfg["tile"], radius, inset=inset)
        Y, X = np.mgrid[0:h, 0:w].astype(np.float64)
        luma = img @ np.array([0.299, 0.587, 0.114])
        self.box = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)

        self._decompose_dark_tile(img, luma, inner, X, Y)

        # Placement: keep the artist's composition. A launcher shows the
        # central 72dp of the 108dp canvas, so the artwork's tile is mapped
        # onto those 72dp (centred on the tile). The glyph then has the same
        # size/position inside the visible icon as in the artwork, but
        self.cx = (x0 + x1) / 2.0
        self.cy = (y0 + y1) / 2.0
        # its core must stay inside the 66dp safe zone (shrink if needed, with 2dp margin).
        ys, xs = np.nonzero(self.alpha > 0.5)
        r_px = np.sqrt((xs + 0.5 - self.cx) ** 2 + (ys + 0.5 - self.cy) ** 2).max()
        self.px_per_dp = max((x1 - x0) / 72.0, r_px / 31.0)
        self.core_radius_dp = r_px / self.px_per_dp

    # -- dark tile, light glyph (Second Brain, ERI Chat, ERI Task) ----------
    def _decompose_dark_tile(self, img, luma, inner, X, Y):
        sel = inner & (luma < np.percentile(luma[inner], 60))
        for _ in range(4):
            coef = fit_surface(img, sel, 1)
            B = eval_surface(coef, X, Y, 1)
            bl = B @ np.array([0.299, 0.587, 0.114])
            sel = inner & (luma < bl + 6)
            sel &= ~ndimage.binary_dilation(luma > bl + 25, iterations=20)
        self.bg_coef = coef
        B = np.clip(B, 0, 254)
        a = np.max(np.clip(img - B, 0, None) / (255.0 - B), axis=2)
        a = np.where(inner, a, 0.0)
        a = np.clip((a - GLOW_FLOOR) / (1 - GLOW_FLOOR), 0, 1)
        # Keep the glow only around the glyph: tile sheen far from it goes.
        dist = ndimage.distance_transform_edt(a < 0.5)
        a = a * (1 - smoothstep(25, 60, dist))
        # premultiplied colour: C = P + (1-a) B
        P = np.clip(img - (1 - a[..., None]) * B, 0, None)
        P = np.minimum(P, a[..., None] * 255.0)
        self.alpha = a
        self.premul = P
        # Monochrome: the stroke cores, glow cut off with a tight ramp.
        mono = smoothstep(0.42, 0.62, a)
        mono = ndimage.binary_opening(mono > 0.5, iterations=1) * mono
        self.mono = mono

    # -- rendering ----------------------------------------------------------
    def _canvas_box(self, dp=108.0):
        half = dp / 2 * self.px_per_dp
        return (self.cx - half, self.cy - half, self.cx + half, self.cy + half)

    def foreground(self, size, dp=108.0):
        rgba = np.dstack([self.premul, self.alpha * 255.0]).clip(0, 255).astype(np.uint8)
        im = Image.frombytes("RGBa", (rgba.shape[1], rgba.shape[0]), rgba.tobytes())
        return _extent(im, self._canvas_box(dp), size).convert("RGBA")

    def monochrome(self, size, dp=108.0, color=(255, 255, 255)):
        m = Image.fromarray((self.mono * 255).clip(0, 255).astype(np.uint8), "L")
        m = _extent(m, self._canvas_box(dp), size)
        out = Image.new("RGBA", (size, size), color + (0,))
        out.putalpha(m)
        return out

    def background(self, size, dp=108.0):
        x0, y0, x1, y1 = self._canvas_box(dp)
        t = (np.arange(size) + 0.5) / size
        X, Y = np.meshgrid(x0 + t * (x1 - x0), y0 + t * (y1 - y0))
        s0, c0, s1, c1 = self.gradient_stops()
        # project on the gradient axis (dp coordinates of the 108dp canvas)
        ox, oy = self._canvas_box()[:2]
        Xd = (X - ox) / self.px_per_dp
        Yd = (Y - oy) / self.px_per_dp
        d = np.array(s1) - np.array(s0)
        tt = np.clip(((Xd - s0[0]) * d[0] + (Yd - s0[1]) * d[1]) / (d @ d), 0, 1)
        c0 = np.array(c0, float)
        c1 = np.array(c1, float)
        B = c0 + tt[..., None] * (c1 - c0)
        return Image.fromarray(np.clip(B, 0, 255).round().astype(np.uint8), "RGB").convert("RGBA")

    def gradient_stops(self):
        """Linear-gradient stops in 108dp canvas coords for the plane fit."""
        coef = self.bg_coef  # rows: 1, x, y ; columns: R G B
        g = coef[1:3] @ np.array([0.299, 0.587, 0.114])  # luma slope (per 1024px)
        u = g / (np.linalg.norm(g) + 1e-9)
        # endpoints: canvas centre +- 54dp along u
        pts = []
        for sgn in (-1, 1):
            xd, yd = 54 + sgn * 54 * u[0], 54 + sgn * 54 * u[1]
            xs = self._canvas_box()[0] + xd * self.px_per_dp
            ys = self._canvas_box()[1] + yd * self.px_per_dp
            xs = np.clip(xs, self.box[0], self.box[2])
            ys = np.clip(ys, self.box[1], self.box[3])
            col = eval_surface(coef, np.array([xs]), np.array([ys]), 1)[0]
            pts.append(((xd, yd), tuple(int(v) for v in np.clip(col, 0, 255).round())))
        (s0, c0), (s1, c1) = pts
        return s0, c0, s1, c1

    def composite(self, size, dp=108.0):
        bg = self.background(size, dp)
        bg.alpha_composite(self.foreground(size, dp))
        return bg

    def stat_icon(self, size):
        """White silhouette, glyph bounding box fitted to 22/24 of the icon."""
        m = self.mono
        ys, xs = np.nonzero(m > 0.5)
        cx = (xs.min() + xs.max() + 1) / 2
        cy = (ys.min() + ys.max() + 1) / 2
        half = max(xs.max() - xs.min(), ys.max() - ys.min()) / 2 * 24 / 22
        im = Image.fromarray((m * 255).astype(np.uint8), "L")
        a = _extent(im, (cx - half, cy - half, cx + half, cy + half), size)
        if size <= 36:  # keep thin strokes visible at mdpi/hdpi
            a = Image.fromarray(np.maximum(np.asarray(a), np.asarray(a.filter(ImageFilter.MaxFilter(3))) * 0.6)
                                .astype(np.uint8), "L")
        out = Image.new("RGBA", (size, size), (255, 255, 255, 0))
        out.putalpha(a)
        return out


def _extent(im, box, size):
    """Crop box (may exceed the image; outside is transparent/black) and resize."""
    x0, y0, x1, y1 = box
    pad = int(max(0, -x0, -y0, x1 - im.width, y1 - im.height)) + 2
    if pad:
        big = Image.new(im.mode, (im.width + 2 * pad, im.height + 2 * pad), 0)
        big.paste(im, (pad, pad))
        im = big
        x0, y0, x1, y1 = x0 + pad, y0 + pad, x1 + pad, y1 + pad
    # supersample first (crop on a fine grid), then Lanczos down
    return im.resize((size, size), Image.LANCZOS, box=(x0, y0, x1, y1))


def hexc(c):
    return "#FF%02X%02X%02X" % tuple(c)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as f:
        f.write(data)


def adaptive_xml(name):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- {name}: generated by design/icons/build_icons.py from design/icons/source/. -->
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher_background" />
    <foreground android:drawable="@drawable/ic_launcher_foreground" />
    <monochrome android:drawable="@drawable/ic_launcher_monochrome" />
</adaptive-icon>
"""


def background_xml(icon):
    s0, c0, s1, c1 = icon.gradient_stops()
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Tile colour of the artwork (linear fit of its dark gradient).
     Generated by design/icons/build_icons.py. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:aapt="http://schemas.android.com/aapt"
    android:width="108dp" android:height="108dp"
    android:viewportWidth="108" android:viewportHeight="108">
    <path android:pathData="M0,0h108v108h-108z">
        <aapt:attr name="android:fillColor">
            <gradient android:type="linear"
                android:startX="{s0[0]:.2f}" android:startY="{s0[1]:.2f}"
                android:endX="{s1[0]:.2f}" android:endY="{s1[1]:.2f}"
                android:startColor="{hexc(c0)}" android:endColor="{hexc(c1)}" />
        </aapt:attr>
    </path>
</vector>
"""


def save_png(im, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im.save(path, optimize=True)


def build_res(icon, res):
    """Write an Android res/ tree for one app."""
    for dpi, f in DENSITIES.items():
        n = int(round(108 * f))
        save_png(icon.foreground(n), f"{res}/drawable-{dpi}/ic_launcher_foreground.png")
        save_png(icon.monochrome(n), f"{res}/drawable-{dpi}/ic_launcher_monochrome.png")
        if icon.cfg["stat"]:
            save_png(icon.stat_icon(int(round(24 * f))), f"{res}/drawable-{dpi}/{icon.cfg['stat']}.png")
    write(f"{res}/drawable/ic_launcher_background.xml", background_xml(icon))
    write(f"{res}/mipmap-anydpi-v26/ic_launcher.xml", adaptive_xml(icon.name))


def shape_mask(size, shape):
    m = Image.new("L", (size * 4, size * 4), 0)
    d = ImageDraw.Draw(m)
    S = size * 4
    if shape == "circle":
        d.ellipse((0, 0, S - 1, S - 1), fill=255)
    elif shape == "squircle":
        n = 5.0
        t = np.linspace(0, 2 * np.pi, 720)
        xs = np.sign(np.cos(t)) * np.abs(np.cos(t)) ** (2 / n)
        ys = np.sign(np.sin(t)) * np.abs(np.sin(t)) ** (2 / n)
        d.polygon([((x + 1) / 2 * (S - 1), (y + 1) / 2 * (S - 1)) for x, y in zip(xs, ys)], fill=255)
    else:  # rounded square
        d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=255)
    return m.resize((size, size), Image.LANCZOS)


def launcher_view(layer_img, size, shape):
    """What a launcher shows: the 108dp layers cropped to the central 72dp and masked."""
    big = layer_img.resize((int(size * 108 / 72),) * 2, Image.LANCZOS)
    o = (big.width - size) // 2
    view = big.crop((o, o, o + size, o + size))
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(view, (0, 0), shape_mask(size, shape))
    return out


def themed_layers(icon, size, dark):
    bg_col = (40, 48, 67) if dark else (217, 227, 255)
    fg_col = (201, 215, 255) if dark else (27, 44, 91)
    im = Image.new("RGBA", (size, size), bg_col + (255,))
    im.alpha_composite(icon.monochrome(size, color=fg_col))
    return im


def previews(icons, out):
    os.makedirs(out, exist_ok=True)
    S = 192
    cols = ["circle", "squircle", "rounded", "themed light", "themed dark", "notif"]
    sheets = []
    for icon in icons:
        layers = icon.composite(int(S * 108 / 72) + 2)
        row = Image.new("RGBA", (len(cols) * (S + 24) + 24, 2 * (S + 24) + 24))
        for r, wall in enumerate([(236, 239, 244, 255), (18, 20, 26, 255)]):
            Image.Image.paste(row, wall[:3], (0, r * (S + 24), row.width, (r + 1) * (S + 24) + 24))
            for c, kind in enumerate(cols):
                x, y = 24 + c * (S + 24), 24 + r * (S + 24)
                if kind in ("circle", "squircle", "rounded"):
                    tile = launcher_view(layers, S, kind)
                elif kind.startswith("themed"):
                    tile = launcher_view(themed_layers(icon, int(S * 108 / 72) + 2, "dark" in kind), S, "circle")
                else:
                    st = icon.stat_icon(48)
                    col = (30, 30, 30) if r == 0 else (240, 240, 240)
                    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
                    tint = Image.new("RGBA", (48, 48), col + (255,))
                    tint.putalpha(st.getchannel("A"))
                    tile.alpha_composite(tint.resize((96, 96), Image.NEAREST), (S // 2 - 96 - 4, S // 2 - 48))
                    tile.alpha_composite(tint.resize((24, 24), Image.LANCZOS), (S // 2 + 30, S // 2 - 12))
                row.alpha_composite(tile, (x, y))
        row.convert("RGB").save(f"{out}/{icon.name}.png")
        # layer breakdown
        L = 216
        parts = [icon.background(L), icon.foreground(L), icon.monochrome(L), icon.composite(L)]
        strip = Image.new("RGB", (4 * (L + 16) + 16, L + 32), (128, 128, 128))
        for i, p in enumerate(parts):
            chk = Image.new("RGBA", (L, L), (200, 200, 200, 255))
            dd = ImageDraw.Draw(chk)
            for yy in range(0, L, 12):
                for xx in range(0, L, 12):
                    if (xx // 12 + yy // 12) % 2:
                        dd.rectangle((xx, yy, xx + 11, yy + 11), fill=(160, 160, 160, 255))
            if i == 2:
                chk = Image.new("RGBA", (L, L), (60, 60, 60, 255))
            chk.alpha_composite(p)
            # red circle = 66dp safe zone
            ImageDraw.Draw(chk).ellipse((L * 21 / 108, L * 21 / 108, L * 87 / 108, L * 87 / 108),
                                        outline=(255, 0, 80, 255))
            strip.paste(chk.convert("RGB"), (16 + i * (L + 16), 16))
        strip.save(f"{out}/{icon.name}-layers.png")
        sheets.append(Image.open(f"{out}/{icon.name}.png"))
    w = max(s.width for s in sheets)
    allsheet = Image.new("RGB", (w, sum(s.height for s in sheets)), (0, 0, 0))
    y = 0
    for s in sheets:
        allsheet.paste(s, (0, y))
        y += s.height
    allsheet.save(f"{out}/all-icons.png")


def web_icons(icon, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for n in (192, 512):
        # "maskable": full-bleed, glyph already inside the 80% safe circle
        icon.composite(n).convert("RGB").save(f"{out_dir}/maskable-{n}.png", optimize=True)
        # "any": the tile as a rounded square on transparent
        launcher_view(icon.composite(int(n * 108 / 72) + 2), n, "rounded").save(f"{out_dir}/icon-{n}.png", optimize=True)
    icon.composite(180, dp=80).convert("RGB").save(f"{out_dir}/apple-touch-icon.png", optimize=True)
    fav = launcher_view(icon.composite(int(64 * 108 / 72) + 2), 64, "rounded")
    fav.resize((32, 32), Image.LANCZOS).save(f"{out_dir}/favicon-32.png", optimize=True)
    fav.save(f"{out_dir}/favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--previews")
    args = ap.parse_args()
    icons = []
    for name, cfg in APPS.items():
        icon = Icon(name, f"{args.src}/{cfg.get('file', name)}.jpg")
        icons.append(icon)
        print(f"{name}: {icon.px_per_dp:.2f}px/dp, glyph core radius {icon.core_radius_dp:.1f}dp (safe zone 33)")
        kit = f"{args.repo}/design/icons/{name}"
        if cfg["module"]:
            build_res(icon, f"{args.repo}/apps/brain-android/{cfg['module']}/src/main/res")
        else:
            build_res(icon, f"{kit}/res")
        os.makedirs(kit, exist_ok=True)
        icon.composite(512).convert("RGB").save(f"{kit}/playstore-512.png", optimize=True)
        launcher_view(icon.composite(int(512 * 108 / 72) + 2), 512, "rounded").save(f"{kit}/ic_launcher-512.png", optimize=True)
        if name == "second-brain":
            web_icons(icon, f"{args.repo}/mem0-dashboard/icons")
        if name == "eri-chat":
            web_icons(icon, f"{kit}/web")
    if args.previews:
        previews(icons, args.previews)


if __name__ == "__main__":
    main()
