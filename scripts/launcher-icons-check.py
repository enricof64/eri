#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Two checks on the launcher icons.

1. Orb palette: every ERI app must use the canonical ERI orb v2 colours (CANON_*), whatever its glyph: the Android adaptive
   layers (foreground + background of every app module and androidApp), the SVG masters design/icons/options/svg/B-orb-*-dark.svg
   (gradient stops + the r=300 orb circles) and, off the glyph, the 1024 px PNG the iOS/desktop generators read. The glyph strokes
   (#0E0F12) are ignored. A per-app hue is NOT allowed (ERI Files/Finance/Mail had one until 2026-12-24).
2. Fail when an app listed in OWN_ICON shares its launcher icon with another Android app (ERI Files was wired to ERI Note's, Finance to Task's, Mail to Task's orb).

Compares the adaptive-icon layers (foreground, background, monochrome) of every apps/brain-android/app-*/ module
that has them, ignoring the generator header comment. Standard library only.
"""
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWN_ICON = {"app-files", "app-finance", "app-mail", "app-archive"}  # apps with their own artwork: none may share layers with any other app (Auto still uses Chat's)
LAYERS = ("ic_launcher_foreground.xml", "ic_launcher_background.xml", "ic_launcher_monochrome.xml")


def digest(path: Path) -> str:
    text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S)
    return hashlib.sha256(re.sub(r"\s+", " ", text).encode()).hexdigest()


CANON_ANDROID = {"FFB3A6FF", "FFF4B860", "00F4B860", "FF7FD6C8", "007FD6C8", "80FFFFFF", "00FFFFFF", "FF1C1D22", "FF08090A", "42B3A6FF", "00B3A6FF", "FF0E0F12"}  # + the glyph ink
CANON_SVG_STOPS = {"#1C1D22", "#08090A", "#F4B860", "#B3A6FF", "#7FD6C8", "#FFF"}  # as written in the masters (lower/upper case folded below)
CANON_ORB_FILL = "#B3A6FF"
PNG_PROBES = ((350, 330), (700, 700), (512, 260), (512, 800))  # inside the 300 px orb or its glow, away from every glyph
PNG_SKIP = {"chat"}  # the Chat tile has a speech-bubble silhouette, not a round orb
PNG_TOL = 6


def android_palette_errors() -> list[str]:
    errs = []
    mods = sorted((ROOT / "apps/brain-android").glob("app-*/src/main/res/drawable")) + [ROOT / "apps/brain-android/androidApp/src/main/res/drawable"]
    for res in mods:
        name = res.parents[3].name
        for layer in ("ic_launcher_foreground.xml", "ic_launcher_background.xml"):
            f = res / layer
            if not f.exists():
                continue
            text = re.sub(r"<!--.*?-->", "", f.read_text(encoding="utf-8"), flags=re.S)
            text = re.sub(r'android:strokeColor="#[0-9A-Fa-f]+"', "", text)  # glyph strokes (#0E0F12)
            cols = {c.upper() for c in re.findall(r'(?:android:color|android:fillColor|android:startColor|android:endColor)="#([0-9A-Fa-f]{8})"', text)}
            extra = cols - CANON_ANDROID
            if extra:
                errs.append(f"{name}/{layer}: colours off the ERI orb v2 canon: {', '.join('#' + c for c in sorted(extra))}")
    return errs


def svg_palette_errors() -> list[str]:
    errs = []
    canon = {c.upper() for c in CANON_SVG_STOPS}
    for f in sorted((ROOT / "design/icons/options/svg").glob("B-orb-*-dark.svg")):
        text = f.read_text(encoding="utf-8")
        stops = {("#FFF" if c.upper() == "#FFFFFF" else c.upper()) for c in re.findall(r'stop-color="(#[0-9A-Fa-f]+)"', text)}
        orbs = {c.upper() for c in re.findall(r'<circle cx="512" cy="512" r="300" fill="(#[0-9A-Fa-f]{6})"', text)}
        if stops - canon:
            errs.append(f"{f.name}: gradient stops off canon: {', '.join(sorted(stops - canon))}")
        if orbs and orbs != {CANON_ORB_FILL}:
            errs.append(f"{f.name}: orb base fill {', '.join(sorted(orbs))} (canon {CANON_ORB_FILL})")
    return errs


def png_palette_errors() -> list[str]:
    try:
        from PIL import Image
    except ImportError:
        return []  # optional: the SVG and VectorDrawable checks above already cover the sources
    d = ROOT / "design/icons/options/png"
    ref = Image.open(d / "B-orb-note-dark.png").convert("RGB")
    errs = []
    for f in sorted(d.glob("B-orb-*-dark.png")):
        app = f.stem.split("-")[2]
        if app in PNG_SKIP:
            continue
        im = Image.open(f)
        if im.mode != "RGB" and app in {"files", "finance", "mail", "messaggi"}:  # the generated ones; the first four are the owner's artwork
            errs.append(f"{f.name}: mode {im.mode}, the iOS marketing icon must be RGB (no alpha)")
        im = im.convert("RGB")
        for xy in PNG_PROBES:
            if app == "brain" and xy == (512, 800):
                continue  # the Brain ring passes close to this probe
            a, b = im.getpixel(xy), ref.getpixel(xy)
            if max(abs(i - j) for i, j in zip(a, b)) > PNG_TOL:
                errs.append(f"{f.name}: pixel {xy} is {a}, the canonical orb has {b}")
                break
    return errs


def main() -> int:
    errors = android_palette_errors() + svg_palette_errors() + png_palette_errors()
    for e in errors:
        print(e)
    seen: dict[tuple, list[str]] = {}
    for res in sorted((ROOT / "apps/brain-android").glob("app-*/src/main/res/drawable")):
        files = [res / n for n in LAYERS]
        if all(f.exists() for f in files):
            seen.setdefault(tuple(digest(f) for f in files), []).append(res.parents[3].name)
    bad = [apps for apps in seen.values() if len(apps) > 1 and OWN_ICON & set(apps)]
    for apps in bad:
        print(f"launcher icon shared by {', '.join(apps)}: give each app its own artwork (design/icons)")
    return 1 if (bad or errors) else 0


if __name__ == "__main__":
    sys.exit(main())
