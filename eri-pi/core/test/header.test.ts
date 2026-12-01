// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { visibleWidth } from "@earendil-works/pi-tui";
import { headerLines, type HeaderFacts, type Styler } from "../src/header.ts";
import type { ColorLevel } from "../src/queri.ts";
import { matchSnapshot, showEscapes, stripAnsi } from "./util.ts";

const FACTS: HeaderFacts = {
  eriVersion: "0.1.0",
  piVersion: "1.3.0",
  project: "eri · main",
  model: "eri-high",
  cwd: "~/src/eri",
};

/** Marks each style so a snapshot shows which theme colour every piece gets. */
const TAGS: Styler = {
  accent: (s) => `<a>${s}</a>`,
  muted: (s) => `<m>${s}</m>`,
  dim: (s) => `<d>${s}</d>`,
  bold: (s) => `<b>${s}</b>`,
};

describe("header", () => {
  for (const width of [30, 50, 80, 120]) {
    for (const level of ["truecolor", "256", "none"] as ColorLevel[]) {
      for (const appearance of ["dark", "light"] as const) {
        it(`${width} columns, ${level}, ${appearance}: fits and matches the snapshot`, () => {
          const lines = headerLines(FACTS, width, { level, appearance, lang: "it" });
          for (const l of lines) assert.ok(visibleWidth(l) <= width, `too wide at ${width}: ${stripAnsi(l)}`);
          matchSnapshot("core", `header-${width}-${level}-${appearance}`, lines.map(showEscapes).join("\n") + "\n");
        });
      }
    }
  }

  it("puts QuERI and the facts side by side from 60 columns, stacks them from 40, drops QuERI below", () => {
    const at = (w: number) => headerLines(FACTS, w, { level: "none", appearance: "dark", lang: "en" }).map(stripAnsi);
    const wide = at(60);
    assert.ok(wide.some((l) => /█|▀/.test(l) && l.includes("ERI Code")));
    const stacked = at(59);
    assert.ok(stacked.some((l) => /▀/.test(l)) && !stacked.some((l) => /▀/.test(l) && l.includes("ERI Code")));
    const narrow = at(39);
    assert.ok(!narrow.some((l) => /[█▀▄]/.test(l)));
    assert.ok(narrow.some((l) => l.startsWith("ERI Code")));
  });

  it("says how to log in when there is no model, and styles each part with the theme", () => {
    const lines = headerLines({ ...FACTS, model: null }, 120, { level: "none", appearance: "dark", lang: "it", style: TAGS });
    const text = lines.join("\n");
    assert.match(text, /<m>modello {3}<\/m><d>nessuno: eri login<\/d>/);
    assert.match(text, /<b><a>ERI Code<\/a><\/b><d> · eri 0\.1\.0<\/d>/);
    assert.ok(!text.includes("Pi"), "the splash header names only ERI (internal ticket #48)");
  });

  it("cuts long facts with an ellipsis instead of wrapping", () => {
    const long = { ...FACTS, cwd: `~/${"x".repeat(200)}` };
    const lines = headerLines(long, 80, { level: "truecolor", appearance: "dark", lang: "en" });
    const access = lines.map(stripAnsi).find((l) => l.includes("access"))!;
    assert.ok(access.endsWith("…"));
    assert.equal(visibleWidth(access), 80);
  });
});
