# App icons

**Active: option B "orb", dark variant** (`options/svg/B-orb-*-dark.svg`) for the five apps this script covers (ERI Telefono and ERI Auto have their own icon resources; ERI Messaggi joined the script after its prototype icon, teal orb, was replaced):

| App | Module | Glyph |
|---|---|---|
| ERI Brain | `androidApp` | orb + gradient ring |
| ERI Chat | `app-chat` | orb with a speech-bubble tail |
| ERI Note | `app-notes` | orb with three text lines |
| ERI Task | `app-tasks` | orb with a check mark |
| ERI Messaggi | `app-messaggi` | orb with an outlined message bubble |
| ERI Files | `app-files` | orb with a folder, sky-blue hue |
| ERI Finance | `app-finance` | orb with a rising line and end dot, inside a ring, emerald hue |
| ERI Mail | `app-mail` | orb with an outlined envelope, rose hue |

ERI Files, ERI Finance and ERI Mail (kits in `eri-files/`, `eri-finance/`, `eri-mail/`) use **exactly** the ERI orb v2 of the other apps: same tile, glow, gradient stops
(`#F4B860` / `#B3A6FF` / `#7FD6C8`), sheen and geometry; only the glyph changes (folder, rising line inside Brain's ring, envelope), so no two apps share an icon.
Until 2026-12-24 these three had their own hue (sky blue, emerald, rose): that was dropped, the orb colours are the brand. `scripts/launcher-icons-check.py` (CI, `checks.yml`)
fails on any launcher layer, SVG master or PNG whose orb colours differ from the canon, and on two apps sharing the same layers. The adaptive-icon layers are staged
in `eri-<app>/android/res/` and copied into the module's `src/main/res`, the iOS marketing icon is
`ios-marketing-1024.png` (opaque, square: Apple rounds it) and `options/png/B-orb-<app>-dark.png` is what the iOS generator
reads. Each kit also has the Play icon (`playstore-512.png`), a 1024x500 Play feature graphic, PNG layers and macOS
squircle/`.icns`/`.ico` files for a future desktop app. Regenerate everything (same docker dependencies as below; Geist is
read from the design system, previews go to `build/icon-previews/preview-sheet.png`):

```sh
docker run --rm -v "$PWD":/repo -w /tmp python:3.12 sh -c \
  "pip -q install pillow==12.3.0 numpy==2.5.4 shapely==2.2.0 svgelements==1.9.6 resvg-py==0.5.0 && \
   python /repo/design/icons/build_files_finance_icons.py --repo /repo --previews /repo/build/icon-previews"
```

The SVG masters (`options/svg/B-orb-{files,finance}-dark.svg`) are the source; edit them, then rerun.

The resources live in `src/main/res`, so debug builds (`io.github.enricof64.eri.debug`,
`….chat.debug`, …, the ones Obtainium installs) get the same icon as release.

## Options

The owner's artwork, 1024×1024, in `options/svg/` (the source) and, for the active option only,
`options/png/` (the iOS generator reads `B-orb-<app>-dark.png`; render any other with the script).
(`<option>-<brain|chat|note|task>-<dark|light>`). The embedded C2PA
metadata was stripped (SVG ~10 KB → ~2 KB, PNG `caBX` chunk removed); the
artwork is unchanged. `--previews DIR` writes `contact-sheet.png` with all of them.

- **A-linea**: gradient line glyphs, no orb (a tiny orb in the chat bubble).
- **B-orb**: the ERI orb is the icon; each app adds its glyph. ← active
- **C-inchiostro**: white ink line glyphs with a small orb accent.

Why dark: the orb's pastel gradient and its lavender glow only read on the dark
tile; on the light tile the glow disappears and the white glyphs of note/task
on the lavender orb have poor contrast. It matches the apps' dark design
system and the dark artwork has no SVG filter, so it converts 1:1 to
VectorDrawable (the light variants use a blurred drop shadow, which does not).

## Switching

```sh
docker run --rm -v "$PWD":/repo -w /tmp python:3.12 sh -c \
  "pip -q install pillow==12.3.0 numpy==2.5.4 shapely==2.2.0 svgelements==1.9.6 resvg-py==0.5.0 && \
   python /repo/design/icons/build_launcher_icons.py --repo /repo \
     --option B-orb --variant dark --previews /repo/build/icon-previews"
```

`--option A-linea|B-orb|C-inchiostro`, `--variant dark|light`. Then update the
"Active" line above. The script rewrites, per app:

| Layer | What | Where |
|---|---|---|
| background | the tile's radial gradient + glow, extended to the full 108dp canvas | `drawable/ic_launcher_background.xml` |
| foreground | orb + glyph, SVG gradients converted 1:1 to VectorDrawable gradients | `drawable/ic_launcher_foreground.xml` |
| monochrome | silhouette for Android 13+ themed icons: glyph cut out of the orb | `drawable/ic_launcher_monochrome.xml` |
| adaptive icon | `ic_launcher` + `ic_launcher_round` | `mipmap-anydpi-v26/` |

The 1024 tile is mapped onto the 72dp visible area of the 108dp canvas (18dp
bleed per side), i.e. the artist's proportions: every glyph stays inside the
66dp safe circle, so circle / squircle / teardrop masks never clip it. If the
artwork uses an SVG filter (the light variants), the foreground becomes a PNG
per density (`drawable-*dpi/ic_launcher_foreground.png`; `--format png` forces
it). There are no legacy `mipmap-*dpi/ic_launcher.png`: `minSdk` is 31, so
every device uses the adaptive icon.

The README shows the orb and the four tiles from `docs/img/logo-orb-{dark,light}.svg`
and `docs/img/apps/*.svg`, cut from `options/svg/B-orb-*` by
`python3 design/icons/build_readme_images.py .` (no dependencies; rerun after
changing the artwork).

It also regenerates `<app>/playstore-512.png` (full tile) and
`<app>/ic_launcher-512.png` (rounded), the dashboard
favicon/PWA icons in `eri-brain-dashboard/icons/` (from ERI Brain) and
`eri-chat/web/`, plus previews in `--previews` (every launcher mask and the
themed icon, light and dark). `previews/` keeps an emulator screenshot (Android 15 launcher); the generated renders are not committed.

## Not touched

Notification small icons: ERI Brain uses the orb v2 silhouette
`core/designsystem/src/main/res/drawable/ic_stat_eri_orb.xml` (core + halo ring,
white on transparent: Android draws small icons as an alpha mask), with the
full-colour orb `eri_orb_color.xml` as large icon / conversation avatar and the
orb lilac `#B3A6FF` as accent. ERI Chat and ERI Task (`drawable-*dpi/ic_stat_*.png`)
are still the v1 glyph silhouettes from `legacy-v1/` (the old JPG artwork and its
`build_icons.py`). Running the legacy script would overwrite the launcher
icons with v1 again (and its `ic_stat_brain` PNGs are no longer used).

## Desktop apps (macOS / Windows)

`python3 design/icons/build_desktop_icons.py` (Pillow only) turns `options/png/B-orb-<app>-dark.png` into the desktop icons:
`apps/eri-desktop/src-tauri/icons/<app>/` (`icon.icns` with the 16-1024 px and @2x entries, `icon.ico`, the PNGs Tauri lists) and the 256 px
`apps/eri-desktop/ui/brand/<app>.png` the app's own windows show. macOS grid: 1024 canvas, 824 px continuous-corner tile (superellipse),
100 px margin, soft shadow, 1 px light inner edge; the Windows `.ico` has no margin or shadow. `--apps chat,brain` limits it, `--out DIR` also writes the 1024 master and an `.iconset`.
