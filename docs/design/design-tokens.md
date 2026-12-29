# Design tokens: layers, census and rules

Status: the web layer shipped with this document; the Compose layer follows in
a separate change and uses the same names (see "Compose").

ERI has one visual language on the web dashboard (`eri-brain-dashboard/css/tokens.css`)
and in the Android/iOS apps (`BrainTheme` in `apps/brain-android/core/designsystem`).
This page fixes the vocabulary so both stay in step and new code stops
inventing one-off values.

## The three layers

| Layer | Answers | Examples (web) | Who reads it |
|---|---|---|---|
| 1. Primitive | "what colour or size is this?" | `--bg`, `--s1`..`--s3`, `--line`, `--t1`..`--t3`, `--rose`, `--r-card` | only `tokens.css` |
| 2. Semantic | "what does it mean?" | `--surface-card`, `--border-subtle`, `--text-secondary`, `--status-danger`, `--elev-2`, `--z-toast`, `--dur-base` | any stylesheet |
| 3. Component | "what does a Card or a Button read?" | `--card-bg`, `--card-radius`, `--btn-min-h` | the component's own rules |

Rules:

1. Component CSS reads layer 2 or 3. A raw hex, a bare `z-index` number or a
   one-off `box-shadow` in a new rule is a review comment.
2. Layer 2 and 3 never change a value; they re-point it. Adopting a token must
   not change how a screen looks.
3. The palette is monochrome. Colour comes from the orb, from 6-8 px dots and
   from small accents. The primary button is `--t1` on `--bg` and inverts with
   the theme.
4. Reduced motion switches every animation and transition off
   (`prefers-reduced-motion` block in `tokens.css`). Nothing essential may
   depend on motion.

## Census (web, at the time of writing)

| Family | State |
|---|---|
| Colour (semantic) | Complete and themed (dark/light); `tokens-contrast.test.mjs` guards the AA ratio of `--t3`. Compatibility aliases (`--surface`, `--text-dim`, `--cyan`...) remain for older sections. |
| Radius | Tokenised (`--r-card`, `--r-list`, `--r-input`, `--r-btn`, `--r-tag`, `--r-pill`). |
| Spacing | `--s-1`..`--s-6` (4 to 32 px); density variables `--pad`, `--gap`, `--fs` written at runtime. |
| Typography | `--font-ui`, `--font-mono`, `--f-xs`..`--f-xl`. Some sections still hard-code `px` sizes. |
| Shadow | Before: three one-off values repeated in 15+ rules. Now: `--elev-0..3`. Remaining literal shadows are migrated section by section. |
| z-index | Before: 20 distinct bare numbers (0, 1, 2, 3, 4, 5, 20, 25, 30, 40-42, 50, 60, 90, 100, 250, 300, 400, 1000). Now: the scale below; `base.css` is migrated and a test keeps it that way. |
| Transition | Before: `.12s`, `.15s`, `.25s`, `.4s` scattered. Now: `--dur-fast/base/slow` and `--ease-out`. |
| Focus | One rule in `base.css`, now `--focus-ring` / `--focus-offset`. |
| Touch target | `--hit-min: 48px`; the settings shell already uses 48 px minimums. |

### z-index scale

| Token | Value | Use |
|---|---|---|
| `--z-base` | 0 | normal flow |
| `--z-raised` | 2 | sticky headers inside a page |
| `--z-sticky` | 20 | bars pinned to the viewport |
| `--z-overlay` | 200 | modal backdrop |
| `--z-sheet` | 250 | bottom sheets |
| `--z-toast` | 300 | toasts and snackbars |
| `--z-top` | 1000 | lightbox, command palette |

Section stylesheets still contain bare numbers from before the scale; map each
to the nearest token when you touch that file (not in bulk: some depend on
local stacking contexts).

## Variants

Card (`.card` + modifier): default, `--subtle` (no fill, quiet), `--panel` (a
page section, larger radius and padding), `--raised` (floats, `--elev-2`).

Button (`.btn` + modifier): `--primary`, `--secondary` (filled muted), `--ghost`
(no border), `--danger`. A bare `.btn` is the outlined secondary.

## Compose

`BrainTheme.colors` (`BrainPalette`) is layer 1+2 and already mirrors the web
tokens (`bg`, `s1`..`s3`, `line`, `line2`, `t1`..`t3`). The Compose layer adds,
with the web names:

- `Elevation` (`e0..e3`), `Dur` (`FAST`, `BASE`, `SLOW`, in ms), `TouchTarget.min = 48.dp`;
- `BrainCard(tone = CardTone.Default | Subtle | Panel | Raised)`;
- `BrainButton(kind = ButtonKind.Primary | Secondary | Outline | Ghost | Danger)`;
  `Outline` is the bare web `.btn`, and the older `filled` flag keeps working
  (true = Primary, false = Outline).

### Census (Compose, at the time of writing)

| Family | State |
|---|---|
| Colour | `BrainPalette` carries the semantic set for both themes. Literals remain in `toColorScheme()` (for example `0xFF303137`, equal to `BrainColors.Surface4`; `0xFFDADAD5`) and in container colours. |
| Radius | `Radii` and `BrainShapes`; components still hard-code `RoundedCornerShape(7.dp)`, `(10.dp)`, `(12.dp)`. |
| Spacing | `Space` scale (4 to 32 dp) plus `gutter`, `margin`, `cardGap`; many call sites use bare `dp` literals. |
| Typography | `BrainType` by role, mapped onto Material's scale in `BrainTypography`. |
| Motion | `Motion` curves; literal `tween(200)` in the switch, `tween(1300)` in the shimmer. `Dur` now names the three durations; call sites migrate only when the value is exactly equal. |
| Alpha | Ad hoc tints (`0.12f`, `0.16f`, `0.5f` for disabled) repeated across components. |
| Shadow | Previously none; `Elevation` introduces the scale, used only by the raised card. |

Reduced motion: `Modifier.shimmer()` is an endless transition; screens that
show it should fall back to a static fill when the system removes animations.

## Accessibility baseline

Contrast AA for text tokens, touch targets at least 48 dp / 48 px, a visible
focus ring, readable fonts and generous spacing (the product is built for
people with dyslexia and ADHD), and no aggressive animation.

### Known gaps

- Light theme status tones are below AA 4.5:1 as body text on white
  (danger about 4.2, ok about 3.9, warn about 3.6); they pass the 3:1 floor for
  icons and large text and are always paired with a label. Darkening them is a
  visual decision left to the owner.
- `.btn` is now 48 px tall on the web (it was 44), matching the touch-target
  rule; a few dense toolbars set their own heights and still need review on a
  real device.
- No automated check of large-text layouts yet: verify with the browser's text
  zoom at 200 percent.
