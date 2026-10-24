# core/designsystem — the master design system

One system for **every app** of `apps/brain-android`: Second Brain (`androidApp`),
ERI Chat (`app-chat`), Notes (`app-notes`), Tasks (`app-tasks`) and the assistant pill.
Source of truth: the redesign handoff (`DESIGN.md`, `ORB.md`). **Monochrome UI** (ink on
paper); colour only comes from **ERI's orb** and from **data** (charts, rings,
calendars, status dots). Never use accents for buttons or text.

## Use it in an app

```kotlin
// build.gradle.kts
implementation(project(":core:designsystem"))

// every Activity
setContent {
    BrainAppTheme {            // user's choice (system / light / dark) + system bar icons
        Surface(color = MaterialTheme.colorScheme.background) { App() }
    }
}

// settings screen
BrainThemePicker()             // «Tema»: Sistema / Chiaro / Scuro (ThemeSettings, per app)
```

`BrainTheme(mode = ThemeMode.DARK)` is the raw theme (default dark, for overlays that
must stay dark: lock screen, caller card). Read tokens with `BrainTheme.colors.*` and
type with `BrainType.*` (or `MaterialTheme`, which is mapped onto them).

## Tokens (`ui/theme/Theme.kt`)

| Token | Dark | Light | Use |
|---|---|---|---|
| `bg` | #0C0D0F | #F7F7F5 | screen background |
| `s1` | #131417 | #FFFFFF | card |
| `s2` | #1B1C20 | #F0F0ED | search field, segmented track, icon tile |
| `s3` | #26272C | #E4E4E0 | ring track, secondary selection |
| `line` / `line2` | white 6 % / 12 % | ink 7 % / 14 % | borders, dividers / outline buttons, chips |
| `t1` `t2` `t3` | #EEEEF0 #A4A6AD #6E7078 | #141518 #575A62 #8A8C93 | text: primary / secondary / meta |
| `glass` | bg 86 % | bg 88 % | nav bar, chips over the halo |
| `amber` `lilac` `aqua` `rose` | #F4B860 #B3A6FF #7FD6C8 #FF8A80 | #B97A12 #6C5BD6 #22907F #CF4A40 | orb + data only |

Data mapping: Family = `family` (aqua), Work = `work` (lilac), Personal = `personal` (amber);
steps amber, sleep lilac, HRV aqua; rose = error / negative.
Material's `ColorScheme` is derived from the tokens (`primary` = t1, `onPrimary` = bg…).
`BrainColors` keeps the static dark values (the orb palette and legacy code);
`amberContainer` & co. are theme-aware tints for legacy screens only.

**Time of day** (`TimeOfDay.now()`): greeting, the Oggi halo (`colors(palette)`) and the
orb `bias` — morning amber→aqua, afternoon aqua→amber, evening amber→lilac, night lilac→aqua.

## Type — Geist + Geist Mono

Bundled in `res/font` (SIL OFL 1.1, licence shipped in `assets/licenses/Geist-OFL.txt`).

`BrainType.display` 600 34 · `screenTitle` 600 30 · `bigNumber` 600 30 tabular ·
`cardTitle` 600 14.5 · `body` 400 15 · `bodySmall` 14 · `meta` 12.5 (t3) · `label` 500 12.5 ·
`navLabel` 500 11 · `overline` Mono 500 11 +0.08em UPPERCASE · `mono` Mono 500 12.

## Shape and spacing

Card radius 22 (`Radii.card`), padding 16×18, 1 px `line`, no shadow, 10 dp apart
(`Space.cardGap`), screen margin 14 (`Space.margin`). Tiles radius 20, icon tiles 12,
everything else a pill. List rows: no card, divider, 20 margin.

## Components (`ui/components`)

| Component | What |
|---|---|
| `BrainCard`, `BrainCardHeader` | card + header (20 dp icon t2, 14.5 title, trailing) |
| `BrainListRow`, `DataDot` | divider row (title 15.5 + meta), coloured dot |
| `BrainChip` | pill 32, outline / filled t1, optional dot or icon |
| `BrainSegmented` | s2 track, s1 thumb with soft shadow |
| `BrainSearchField` | pill 46, s2, no border |
| `BrainBadge` | t1 fill, bg text, 99+ |
| `BrainRing` | 270° arc, stroke 5, rounded caps (`RingMath`) |
| `BrainSparkline` | 1.6 dp line + end dot |
| `BrainNavBar`, `NavSlot` | glass bar 78 dp, 5 slots, centre orb 30 dp above the bar |
| `BrainTile`, `BrainOutlineIconButton`, `Overline` | «Altro» tile, 38 dp outline button, mono overline |
| `BrainButton` | pill button, `filled` (t1) or outline (`line2`) |
| `BrainSwitch` | 44×26, t1/s3 track |
| `BrainDashedEmpty`, `BrainDashedTile`, `Modifier.dashedOutline` | dashed empty state / «add» tile |
| `BrainStepsPill`, `BrainStep` | «N passaggi · 24 s» pill → timeline (ask-user step amber) |
| `BrainThemePicker` | settings card for the theme |

## EriOrb v2 (`ui/components/VoiceOrb.kt`, spec `ORB.md`)

Layers: halo, ambient rings, voice ripples, tap ripples, thinking comets, blob core
(48-point path, conic fill), plasma (SCREEN), specular; soft shadow on light themes.
Five modes (`OrbMode`: IDLE, LISTENING, THINKING, SPEAKING, ERROR); the look glides at
6.5/s, the level rises at 22/s and falls at 5/s (`VoiceOrbMotion`, unit-tested).

```kotlin
// live audio (pill, voice modes): one VoiceVisuals per screen drives orb + waveform
val v = rememberVoiceVisuals(mode, inputLevel = { mic }, outputLevel = { tts })
VoiceOrb(v, size = 84.dp, style = OrbStyle.Nav.copy(bias = TimeOfDay.now().bias))
VoiceWaveform(v, Modifier.height(40.dp))

// no audio (avatars, status)
EriOrb(size = 28.dp, mode = OrbMode.SPEAKING, style = OrbStyle.Avatar)
```

| `OrbStyle` | Size | Core | Flags |
|---|---|---|---|
| `Nav` | 84 | 0.5 | halo |
| `TopBar` | 28 | 0.56 | no halo (+ time-of-day bias) |
| `Hero` | 250 (Chat 230) | 0.4 | interactive (pull, press, tap ripples), rings |
| `VoiceMode` | 300 | 0.4 | interactive, rings |
| `Avatar` | 26–28 | 0.62 | no halo |
| `Status` | 52 | 0.56 | no halo |
| `Voice` | 40–46 | 0.56 | halo: assistant pill, voice strips |
| `ComposerButton` | 44 | 0.6 | no halo |

Performance: drawn on the native canvas with cached paints, paths and gradients (no
allocation per frame), ~30 fps when idle, ~24 fps in battery saver, paused below
STARTED, frozen with reduced motion. The frame loop is `withFrameNanos` on the
composition's clock: in the assistant pill that is the session's
`FallbackFrameClock` (vsync or timer), so the pill never depends on vsync alone.

## Previews and screenshots

Compose previews live next to the components. The debug build of Second Brain has
`DesignGalleryActivity` (shell, orb states, components, light/dark) for emulator
screenshots: see its KDoc.
