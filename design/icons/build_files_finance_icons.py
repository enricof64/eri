#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Icon kits for ERI Files, ERI Finance and ERI Mail (same family as Chat/Brain/Note/Task).

    python design/icons/build_files_finance_icons.py --repo . [--previews DIR]

Source : design/icons/options/svg/B-orb-{files,finance,mail}-dark.svg  (1024 tile: the ERI orb v2, identical palette and
         geometry to the other four; Files = page with a folded corner, Finance = rising line + end dot inside the ring, emerald; Mail = envelope, rose).
Output, per app, in design/icons/<kit>/ (kit = eri-files | eri-finance | eri-mail):
  playstore-512.png, ic_launcher-512.png         Play Store icon (full tile) and its rounded variant
  ios-marketing-1024.png                         App Store icon: 1024 RGB, NO alpha, square corners (iOS rounds it)
  android/res/                                   adaptive icon: background / foreground / monochrome VectorDrawables
                                                 + mipmap-anydpi-v26/ic_launcher(.round).xml (NOT wired into any module)
  android/layers-png/                            the same three layers as PNG, 432 px (108 dp @4x) and per density
  macos/                                         icon-1024.png (squircle + margin + shadow), icon-512.png, icon.icns,
                                                 icon.ico, icon-flat-256.png (same style as the desktop generator of PR #201)
  feature-graphic-1024x500.png                   Google Play feature graphic
and design/icons/options/png/B-orb-<app>-dark.png (what the iOS generator reads).
--previews DIR writes preview-sheet.png (+ launcher-masks / home-* sheets): the six apps, light and dark, at 150/60/29 px.

Dependencies: the same as build_launcher_icons.py (pillow numpy shapely svgelements resvg-py), see README.md. Text on the
feature graphics uses Geist from the design system (apps/brain-android/core/designsystem/.../font/).
"""
import argparse
import io
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_launcher_icons as bl  # noqa: E402
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont  # noqa: E402

KITS = {"files": "eri-files", "finance": "eri-finance", "mail": "eri-mail"}
BASE = {"files": (0xB3, 0xA6, 0xFF), "finance": (0xB3, 0xA6, 0xFF), "mail": (0xB3, 0xA6, 0xFF)}  # the canonical orb lavender (#B3A6FF), same as Brain/Chat/Note/Task: only the glyph differs per app
TITLE = {"files": "ERI Files", "finance": "ERI Finance", "mail": "ERI Mail"}
TAGLINE = {"files": ("Every document,", "right where you left it."),
           "finance": ("Your money,", "calmly in focus."),
           "mail": ("Your inbox,", "calm and private.")}
FONT_DIR = "apps/brain-android/core/designsystem/src/androidMain/res/font"
CANVAS, BODY, SQUIRCLE_N, SS = 1024, 824, 5.0, 4
ICNS = [(b"icp4", 16), (b"icp5", 32), (b"icp6", 64), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024),
        (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512)]


# ---------------------------------------------------------------- macOS (same maths as build_desktop_icons.py)
def squircle_mask(size, n=SQUIRCLE_N):
    big, r, pts = size * SS, size * SS / 2, []
    for i in range(720):
        t = 2 * math.pi * i / 720
        c, s = math.cos(t), math.sin(t)
        pts.append((r + r * math.copysign(abs(c) ** (2 / n), c), r + r * math.copysign(abs(s) ** (2 / n), s)))
    m = Image.new("L", (big, big), 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m.resize((size, size), Image.LANCZOS)


def sq_body(tile, size):
    art = tile.convert("RGBA").resize((size, size), Image.LANCZOS)
    mask = squircle_mask(size)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(art, (0, 0), mask)
    w = max(1, round(size / 820))
    edge = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(2 * w + 1)))
    light = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    light.putalpha(edge.point(lambda v: int(v * 0.16)))
    return Image.alpha_composite(out, light)


def mac_master(tile):
    b = sq_body(tile, BODY)
    off = (CANVAS - BODY) // 2
    layer = Image.new("L", (CANVAS, CANVAS), 0)
    layer.paste(squircle_mask(BODY).point(lambda v: int(v * 0.5)), (off, off + 12))
    shadow = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    shadow.putalpha(layer.filter(ImageFilter.GaussianBlur(14)))
    shadow.paste(b, (off, off), b)
    return shadow


def png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def icns(m):
    body = b""
    for typ, px in ICNS:
        d = png_bytes(m.resize((px, px), Image.LANCZOS))
        body += typ + (len(d) + 8).to_bytes(4, "big") + d
    return b"icns" + (len(body) + 8).to_bytes(4, "big") + body


# ------------------------------------------------------------------------------ feature graphic
def feature_graphic(repo, glyph, tile):
    W, H = 1024, 500
    img = Image.new("RGB", (W, H), (8, 9, 10))
    px = img.load()
    for y in range(H):  # same radial dark gradient as the tile (#1C1D22 -> #08090A)
        for x in range(0, W):
            d = min(1.0, math.hypot(x - 512, y - 130) / 900)
            v = 0x1C + (0x08 - 0x1C) * d
            px[x, y] = (round(v), round(v + (1 if d < 1 else 0)), round(v + 4 * (1 - d)))
    col = BASE[glyph]
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((-40, 40, 460, 540), fill=col + (90,))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    ring = Image.new("RGBA", (W, H), (0, 0, 0, 0))  # faint orb halo rings on the right, echoing the Brain ring
    rd = ImageDraw.Draw(ring)
    for i, r in enumerate((300, 400, 500)):
        rd.ellipse((W - 90 - r, H / 2 - r, W - 90 + r, H / 2 + r), outline=col + (34 - 9 * i,), width=3)
    img = Image.alpha_composite(img, ring)
    icon = bl.rounded(tile, 264)
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((80, 142, 344, 406), radius=60, fill=(0, 0, 0, 150))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(18)))
    img.alpha_composite(icon, (72, 118))
    fd = os.path.join(repo, FONT_DIR)
    big = ImageFont.truetype(f"{fd}/geist_bold.ttf", 78)
    mid = ImageFont.truetype(f"{fd}/geist_regular.ttf", 32)
    d = ImageDraw.Draw(img)
    d.text((392, 150), TITLE[glyph], font=big, fill=(244, 244, 247))
    for i, line in enumerate(TAGLINE[glyph]):
        d.text((394, 262 + i * 44), line, font=mid, fill=(176, 179, 192))
    d.rounded_rectangle((394, 244, 394 + 64, 248), radius=2, fill=col)
    return img.convert("RGB")


# ------------------------------------------------------------------------------------ preview sheet
def preview_sheet(repo, out):
    apps = [("Chat", "chat"), ("Brain", "brain"), ("Note", "note"), ("Task", "task"), ("Messaggi", "messaggi"), ("Files", "files"), ("Finance", "finance"), ("Mail", "mail")]
    tiles = [(n, Image.open(f"{repo}/design/icons/options/png/B-orb-{g}-dark.png").convert("RGB")) for n, g in apps]  
    fd = os.path.join(repo, FONT_DIR)
    lab, head = ImageFont.truetype(f"{fd}/geist_medium.ttf", 22), ImageFont.truetype(f"{fd}/geist_bold.ttf", 26)
    cw, ph, M = 190, 420, 40
    W = M * 2 + cw * len(tiles)
    sheet = Image.new("RGB", (W, ph * 2), (0, 0, 0))
    for r, (name, bg, fg, sub) in enumerate((("Light home screen", (0xE9, 0xE7, 0xE2), (0x1B, 0x1D, 0x22), (0x6B, 0x6E, 0x78)),
                                              ("Dark home screen", (0x14, 0x15, 0x1A), (0xF1, 0xF1, 0xF4), (0x9A, 0x9D, 0xAA)))):
        y0 = r * ph
        ImageDraw.Draw(sheet).rectangle((0, y0, W, y0 + ph), fill=bg)
        d = ImageDraw.Draw(sheet)
        d.text((M, y0 + 24), name, font=head, fill=fg)
        for i, (n, t) in enumerate(tiles):
            cx = M + i * cw + cw // 2
            ic = bl.rounded(t, 150)
            sheet.paste(ic, (cx - 75, y0 + 80), ic)
            d.text((cx - d.textlength(n, font=lab) / 2, y0 + 240), n, font=lab, fill=fg)
            for px_, yy in ((60, y0 + 290), (29, y0 + 370)):
                s = bl.rounded(t, px_)
                sheet.paste(s, (cx - px_ // 2, yy), s)
            d.text((cx + 48, y0 + 296), "60", font=lab, fill=sub)
            d.text((cx + 34, y0 + 366), "29", font=lab, fill=sub)
    sheet.save(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--previews", help="directory for preview-sheet.png")
    args = ap.parse_args()
    repo = args.repo
    icons = []
    for glyph, kit in KITS.items():
        bl.APPS[glyph] = (kit, "")
        kdir = f"{repo}/design/icons/{kit}"
        ic = bl.build_app(repo, "B-orb", "dark", glyph, "vector", res=f"{kdir}/android/res")
        art = open(f"{repo}/design/icons/options/svg/B-orb-{glyph}-dark.svg", encoding="utf-8").read()
        tile = bl.render(art, 1024)
        flat = tile.convert("RGB")  # opaque: the tile fills the canvas, so no alpha and no rounded corners
        flat.save(f"{repo}/design/icons/options/png/B-orb-{glyph}-dark.png", optimize=True)
        flat.save(f"{kdir}/ios-marketing-1024.png", optimize=True)
        lay = f"{kdir}/android/layers-png"
        os.makedirs(lay, exist_ok=True)
        for k in ("bg", "fg", "mono"):
            ic[k].save(f"{lay}/ic_launcher_{ {'bg': 'background', 'fg': 'foreground', 'mono': 'monochrome'}[k] }-432.png", optimize=True)
            for dens, f in bl.DENSITIES.items():
                os.makedirs(f"{lay}/drawable-{dens}", exist_ok=True)
                n = round(108 * f)
                ic[k].resize((n, n), Image.LANCZOS).save(
                    f"{lay}/drawable-{dens}/ic_launcher_{ {'bg': 'background', 'fg': 'foreground', 'mono': 'monochrome'}[k] }.png", optimize=True)
        mac = f"{kdir}/macos"
        os.makedirs(mac, exist_ok=True)
        m = mac_master(tile)
        m.save(f"{mac}/icon-1024.png", optimize=True)
        m.resize((512, 512), Image.LANCZOS).save(f"{mac}/icon-512.png", optimize=True)
        sq_body(tile, 256).save(f"{mac}/icon-flat-256.png", optimize=True)
        sq_body(tile, CANVAS).save(f"{mac}/icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
        with open(f"{mac}/icon.icns", "wb") as f:
            f.write(icns(m))
        feature_graphic(repo, glyph, tile).save(f"{kdir}/feature-graphic-1024x500.png", optimize=True)
        icons.append(ic)
        print(f"{kit}: done")
    # ERI Messaggi: its launcher resources come from build_launcher_icons.py; here only the 1024 tile the iOS generator reads
    msg_svg = open(f"{repo}/design/icons/options/svg/B-orb-messaggi-dark.svg", encoding="utf-8").read()
    bl.render(msg_svg, 1024).convert("RGB").save(f"{repo}/design/icons/options/png/B-orb-messaggi-dark.png", optimize=True)
    if args.previews:
        os.makedirs(args.previews, exist_ok=True)
        preview_sheet(repo, f"{args.previews}/preview-sheet.png")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:  # Messaggi rendered into a temp dir: its real resources come from build_launcher_icons.py
            msg = bl.build_app(repo, "B-orb", "dark", "messaggi", "vector", res=tmp)
        bl.previews([msg] + icons, args.previews, "messaggi-files-finance")  # masks, themed icons, safe zone


if __name__ == "__main__":
    main()
