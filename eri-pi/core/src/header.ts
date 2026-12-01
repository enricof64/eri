// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The splash header of an interactive session (plan §7.1): QuERI on the left,
 * the session facts on the right, the same facts as the web banner
 * (`bannerFacts` in mem0-dashboard/js/chat/code.js). At start a colour sweep
 * crosses the duck once (queri.ts `renderQueriSweep`); the live animation by
 * phase is M2.
 *
 * Layout by terminal width:
 *   ≥ 60 columns  QuERI and the facts side by side
 *   40–59         the facts under QuERI
 *   < 40          the facts only
 * Every line is cut to the width: Pi rejects a component line wider than the
 * terminal.
 */
import { truncateToWidth } from "@earendil-works/pi-tui";
import { t, type Lang } from "./i18n.ts";
import { QUERI_COLS, renderQueri, type Appearance, type ColorLevel } from "./queri.ts";

export interface HeaderFacts {
  eriVersion: string;
  piVersion: string;
  /** "repo · branch", or the directory name outside a git repository. */
  project: string;
  /** The model id, or null when no model is available yet (not logged in). */
  model: string | null;
  /** The working directory, shown with `~` for the home directory. */
  cwd: string;
}

/** How text is coloured: Pi's theme in the TUI, plain in tests. */
export interface Styler {
  accent(s: string): string;
  muted(s: string): string;
  dim(s: string): string;
  bold(s: string): string;
}

export const PLAIN: Styler = { accent: (s) => s, muted: (s) => s, dim: (s) => s, bold: (s) => s };

export interface HeaderOptions {
  level: ColorLevel;
  appearance: Appearance;
  lang: Lang;
  style?: Styler;
  /** QuERI's lines for this frame (the splash sweep); default the still duck. */
  duck?: string[];
}

export const SIDE_BY_SIDE_MIN = 60;
export const QUERI_MIN = 40;
const GAP = "   ";
/** Facts start this many lines below QuERI's top, so they sit by its body. */
const FACTS_TOP = 2;

export function factLines(f: HeaderFacts, lang: Lang, style: Styler = PLAIN): string[] {
  const labels = [t(lang, "project"), t(lang, "model"), t(lang, "access")];
  const pad = Math.max(...labels.map((l) => l.length)) + 2;
  const row = (label: string, value: string) => style.muted(label.padEnd(pad)) + value;
  return [
    // Built on Pi (earendil-works/pi, MIT): `eri --version` and `/doctor` carry
    // that credit (`f.piVersion` stays part of `HeaderFacts` for them); the
    // splash a person sees every session names only ERI (internal ticket #48).
    `${style.bold(style.accent("ERI Code"))}${style.dim(` · eri ${f.eriVersion}`)}`,
    style.muted(t(lang, "hello")),
    "",
    row(labels[0], f.project),
    row(labels[1], f.model ?? style.dim(t(lang, "noModel"))),
    row(labels[2], `${t(lang, "local")} · ${f.cwd}`),
    "",
    style.dim(t(lang, "hints")),
  ];
}

export function headerLines(f: HeaderFacts, width: number, o: HeaderOptions): string[] {
  const style = o.style ?? PLAIN;
  const facts = factLines(f, o.lang, style);
  const cut = (s: string, w: number) => (w <= 0 ? "" : truncateToWidth(s, w, "…"));
  let out: string[];
  if (width >= SIDE_BY_SIDE_MIN) {
    const duck = o.duck ?? renderQueri(o.level, o.appearance);
    const room = width - QUERI_COLS - GAP.length;
    const n = Math.max(duck.length, FACTS_TOP + facts.length);
    out = [];
    for (let i = 0; i < n; i++) {
      const left = duck[i] ?? " ".repeat(QUERI_COLS);
      const right = facts[i - FACTS_TOP] ?? "";
      out.push(right ? left + GAP + cut(right, room) : left);
    }
  } else if (width >= QUERI_MIN) {
    out = [...(o.duck ?? renderQueri(o.level, o.appearance)), "", ...facts.map((l) => cut(l, width))];
  } else {
    out = facts.map((l) => cut(l, width));
  }
  return ["", ...out, ""];
}
