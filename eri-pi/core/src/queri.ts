// SPDX-License-Identifier: AGPL-3.0-only
/**
 * QuERI in the terminal (plan §7.1): 25×25 pixels → 25 columns × 13 rows of
 * half blocks. `▀` takes the upper pixel as foreground and the lower one as
 * background; `▄` is used when only the lower pixel is opaque, so a
 * transparent pixel always shows the terminal's own background.
 *
 * Three colour levels: truecolor (24-bit SGR), 256 colours (the 6×6×6 cube and
 * the grey ramp, picked by perceptual distance, never the 16 user-themed
 * colours) and none (a monochrome silhouette). An SGR sequence is written only
 * when the colour changes, and every line ends with a reset, because Pi resets
 * styling after each rendered line anyway and a dangling background would
 * bleed into the facts next to the duck.
 *
 * Pure functions: no I/O, no Pi import, so the same code renders the header in
 * the CLI and in tests.
 */
import { QUERI_ROWS, QUERI_SIZE } from "./queri-pixels.ts";

export type ColorLevel = "truecolor" | "256" | "none";
export type Appearance = "dark" | "light";

type Rgb = readonly [number, number, number];

/** The duck's white outline would vanish on a light background: draw it light grey there. */
const LIGHT_OUTLINE: Rgb = [0xc8, 0xc8, 0xc8];

/**
 * The colour level for QuERI, from the environment (plan §7.1):
 * `NO_COLOR` → none; `PI_TRUE_COLOR=1|0` forces Pi's own override either way;
 * `COLORTERM=truecolor|24bit` → truecolor; a `TERM` with `256color` → 256;
 * anything else → none. `override` is the `--color` flag of the CLI.
 */
export function detectColorLevel(env: NodeJS.ProcessEnv, override?: string): ColorLevel {
  if (override === "truecolor" || override === "256" || override === "none") return override;
  if (env.NO_COLOR !== undefined && env.NO_COLOR !== "") return "none";
  const forced = (env.PI_TRUE_COLOR ?? "").toLowerCase();
  if (forced === "1" || forced === "true") return "truecolor";
  const colorterm = (env.COLORTERM ?? "").toLowerCase();
  if (forced !== "0" && forced !== "false" && (colorterm === "truecolor" || colorterm === "24bit")) {
    return "truecolor";
  }
  if (/256col/i.test(env.TERM ?? "")) return "256";
  return "none";
}

function hexAt(row: string, x: number): string | null {
  const hex = row.slice(x * 6, x * 6 + 6);
  return hex.length === 6 && hex[0] !== "-" ? hex : null;
}

function toRgb(hex: string): Rgb {
  return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
}

/** The duck's pixels as RGB (null = transparent), with the light-theme outline applied. */
export function queriPixels(appearance: Appearance = "dark", rows: readonly string[] = QUERI_ROWS): (Rgb | null)[][] {
  return rows.map((row) => {
    const line: (Rgb | null)[] = [];
    for (let x = 0; x < QUERI_SIZE; x++) {
      const hex = hexAt(row, x);
      if (hex === null) line.push(null);
      else if (appearance === "light" && hex.toUpperCase() === "FFFFFF") line.push(LIGHT_OUTLINE);
      else line.push(toRgb(hex));
    }
    return line;
  });
}

// ── 256 colours ──────────────────────────────────────────────────────────────

const CUBE_LEVELS = [0, 95, 135, 175, 215, 255] as const;

/** OKLab of an sRGB colour: distances there follow perceived difference. */
function oklab([r, g, b]: Rgb): Rgb {
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  const [lr, lg, lb] = [lin(r), lin(g), lin(b)];
  const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
  const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
  const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

let palette256: { index: number; lab: Rgb }[] | null = null;

function palette(): { index: number; lab: Rgb }[] {
  if (palette256) return palette256;
  const out: { index: number; lab: Rgb }[] = [];
  for (let i = 16; i <= 231; i++) {
    const n = i - 16;
    out.push({ index: i, lab: oklab([CUBE_LEVELS[Math.floor(n / 36)], CUBE_LEVELS[Math.floor(n / 6) % 6], CUBE_LEVELS[n % 6]]) });
  }
  for (let i = 232; i <= 255; i++) {
    const v = 8 + 10 * (i - 232);
    out.push({ index: i, lab: oklab([v, v, v]) });
  }
  palette256 = out;
  return out;
}

const nearestCache = new Map<string, number>();

/** The xterm-256 index (16–255) closest to `rgb` in OKLab. Indexes 0–15 are user-themed: never used. */
export function nearest256(rgb: Rgb): number {
  const key = rgb.join(",");
  const hit = nearestCache.get(key);
  if (hit !== undefined) return hit;
  const [l, a, b] = oklab(rgb);
  let best = 16;
  let bestD = Infinity;
  for (const p of palette()) {
    const d = (p.lab[0] - l) ** 2 + (p.lab[1] - a) ** 2 + (p.lab[2] - b) ** 2;
    if (d < bestD) {
      bestD = d;
      best = p.index;
    }
  }
  nearestCache.set(key, best);
  return best;
}

// ── rendering ────────────────────────────────────────────────────────────────

function sgr(rgb: Rgb, level: ColorLevel, ground: 38 | 48): string {
  return level === "truecolor"
    ? `\x1b[${ground};2;${rgb[0]};${rgb[1]};${rgb[2]}m`
    : `\x1b[${ground};5;${nearest256(rgb)}m`;
}

/**
 * The duck as terminal lines: 13 lines of exactly 25 visible columns each.
 * Lines are cached per (level, appearance): the art is fixed.
 */
const renderCache = new Map<string, string[]>();

export function renderQueri(level: ColorLevel, appearance: Appearance = "dark"): string[] {
  const key = `${level}/${appearance}`;
  const hit = renderCache.get(key);
  if (hit) return hit;
  const lines = renderPixels(queriPixels(appearance), level);
  renderCache.set(key, lines);
  return lines;
}

function renderPixels(px: (Rgb | null)[][], level: ColorLevel): string[] {
  const lines: string[] = [];
  for (let y = 0; y < QUERI_SIZE; y += 2) {
    let line = "";
    // the SGR currently in effect on this line ("" = terminal default): compared as
    // written, so two pixels that map to the same 256-colour index cost nothing
    let fg = "";
    let bg = "";
    for (let x = 0; x < QUERI_SIZE; x++) {
      const top = px[y][x];
      const bot = y + 1 < QUERI_SIZE ? px[y + 1][x] : null;
      if (level === "none") {
        line += top && bot ? "█" : top ? "▀" : bot ? "▄" : " ";
        continue;
      }
      // the cell: glyph, wanted foreground (null = keep), wanted background (null = default)
      const [glyph, wantFg, wantBg]: [string, Rgb | null, Rgb | null] =
        top && bot ? ["▀", top, bot] : top ? ["▀", top, null] : bot ? ["▄", bot, null] : [" ", null, null];
      const bgSgr = wantBg ? sgr(wantBg, level, 48) : "";
      if (bgSgr !== bg) {
        line += bgSgr || "\x1b[49m";
        bg = bgSgr;
      }
      const fgSgr = wantFg ? sgr(wantFg, level, 38) : fg;
      if (fgSgr !== fg) {
        line += fgSgr;
        fg = fgSgr;
      }
      line += glyph;
    }
    lines.push(level === "none" ? line : `${line}\x1b[0m`);
  }
  return lines;
}

/** Columns and rows QuERI takes on screen. */
export const QUERI_COLS = QUERI_SIZE;
export const QUERI_LINES = Math.ceil(QUERI_SIZE / 2);

// ── motion (plan §7.2; decision 7) ───────────────────────────────────────────

/** The orb v2 palette (mem0-dashboard/js/orb.js): amber, lilac, aqua, rose. */
export const ORB_PALETTE = {
  amber: [0xf4, 0xb8, 0x60] as Rgb,
  lilac: [0xb3, 0xa6, 0xff] as Rgb,
  aqua: [0x7f, 0xd6, 0xc8] as Rgb,
  rose: [0xff, 0x8a, 0x80] as Rgb,
};

/**
 * Frames per second for QuERI's motion: 12 in a local truecolor terminal, 6
 * over ssh (output costs bandwidth there), 0 (still) on 256 colours, without
 * colour, without a terminal, or when asked (`--no-anim`, ERI_NO_ANIM=1).
 */
export function animationFps(env: NodeJS.ProcessEnv, level: ColorLevel, opts: { noAnim?: boolean; tty?: boolean } = {}): number {
  if (level !== "truecolor" || opts.noAnim || opts.tty === false) return 0;
  if (["1", "true", "yes"].includes((env.ERI_NO_ANIM ?? "").toLowerCase())) return 0;
  return env.SSH_CONNECTION || env.SSH_TTY || env.SSH_CLIENT ? 6 : 12;
}

const mix = (a: Rgb, b: Rgb, t: number): Rgb => [
  Math.round(a[0] + (b[0] - a[0]) * t),
  Math.round(a[1] + (b[1] - a[1]) * t),
  Math.round(a[2] + (b[2] - a[2]) * t),
];

/** The conic gradient of the orb's fill: amber → lilac → aqua → amber, `turn` in [0, 1). */
export function conic(turn: number): Rgb {
  const stops = [ORB_PALETTE.amber, ORB_PALETTE.lilac, ORB_PALETTE.aqua, ORB_PALETTE.amber];
  const t = (((turn % 1) + 1) % 1) * 3;
  const i = Math.floor(t);
  return mix(stops[i], stops[i + 1], t - i);
}

const isOutline = (c: Rgb) => (c[0] === c[1] && c[1] === c[2] && (c[0] === 0 || c[0] >= 0xc8));

export const SWEEP_MS = 1200;

const sweepCache = new Map<string, string[]>();

/**
 * One frame of the splash sweep: a diagonal wave of the orb's colours crosses
 * the duck once. Only the coloured cells move; the black and white outline
 * stays, so the drawing never deforms. `progress` 0..1 (≥ 1 = the still duck).
 */
export function renderQueriSweep(level: ColorLevel, appearance: Appearance, progress: number): string[] {
  if (level === "none" || progress >= 1 || progress < 0) return renderQueri(level, appearance);
  const step = Math.round(progress * 48) / 48;
  const key = `${level}/${appearance}/${step}`;
  const hit = sweepCache.get(key);
  if (hit) return hit;
  const front = step * 1.5 - 0.25;
  const px = queriPixels(appearance).map((row, y) =>
    row.map((c, x) => {
      if (!c || isOutline(c)) return c;
      const d = (x + y) / 48;
      const strength = Math.exp(-(((d - front) / 0.14) ** 2));
      const turn = Math.atan2(y - 12, x - 12) / (2 * Math.PI) + step * 0.5;
      return mix(c, conic(turn), 0.9 * strength);
    }),
  );
  const lines = renderPixels(px, level);
  sweepCache.set(key, lines);
  return lines;
}

/**
 * The working indicator next to the activity line: QuERI's head as two
 * half-block cells whose colour turns around the orb's gradient.
 */
export function miniQueriFrames(level: ColorLevel, n = 12): string[] {
  if (level === "none") return [];
  const frames: string[] = [];
  for (let i = 0; i < n; i++) {
    const a = conic(i / n);
    const b = conic(i / n + 0.33);
    frames.push(`${sgr(a, level, 38)}▟${sgr(b, level, 38)}▙\x1b[39m`);
  }
  return frames;
}
