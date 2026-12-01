// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { QUERI_ROWS } from "../src/queri-pixels.ts";
import { animationFps, conic, detectColorLevel, miniQueriFrames, nearest256, queriPixels, renderQueri, renderQueriSweep, type ColorLevel } from "../src/queri.ts";
import { matchSnapshot, repoRoot, showEscapes, stripAnsi } from "./util.ts";

const LEVELS: ColorLevel[] = ["truecolor", "256", "none"];

/** The quoted 150-character rows of a source file (JS or Kotlin). */
function rowsIn(path: string): string[] {
  return [...readFileSync(join(repoRoot(), path), "utf8").matchAll(/["']([0-9A-F-]{150})["']/g)].map((m) => m[1]);
}

describe("QuERI pixels", () => {
  it("are the same 25×25 rows as the web and the Android app", () => {
    assert.equal(QUERI_ROWS.length, 25);
    for (const r of QUERI_ROWS) assert.match(r, /^(?:[0-9A-F]{6}|-{6}){25}$/);
    assert.deepEqual(rowsIn("mem0-dashboard/js/chat/queri.js"), [...QUERI_ROWS]);
    assert.deepEqual(
      rowsIn("apps/brain-android/core/chatui/src/commonMain/kotlin/io/github/enricof64/eri/chat/code/QueriPixels.kt"),
      [...QUERI_ROWS],
    );
  });

  it("draw the white outline light grey on a light theme", () => {
    const dark = queriPixels("dark").flat().filter(Boolean).map(String);
    const light = queriPixels("light").flat().filter(Boolean).map(String);
    assert.ok(dark.includes("255,255,255"));
    assert.ok(!light.includes("255,255,255"));
    assert.equal(dark.length, light.length, "only colours change, never the silhouette");
  });
});

describe("renderQueri", () => {
  for (const level of LEVELS) {
    for (const appearance of ["dark", "light"] as const) {
      it(`${level} ${appearance}: 13 lines of 25 columns, reset at each line end`, () => {
        const lines = renderQueri(level, appearance);
        assert.equal(lines.length, 13);
        for (const l of lines) {
          assert.equal([...stripAnsi(l)].length, 25);
          if (level !== "none") assert.ok(l.endsWith("\x1b[0m"));
        }
        matchSnapshot("core", `queri-${level}-${appearance}`, lines.map(showEscapes).join("\n") + "\n");
      });
    }
  }

  it("mono is the silhouette only: no escape sequence at all", () => {
    for (const l of renderQueri("none")) assert.match(l, /^[ █▀▄]{25}$/);
  });

  it("writes a colour only when it changes", () => {
    for (const level of ["truecolor", "256"] as const) {
      for (const l of renderQueri(level)) {
        let fg: string | null = null;
        let bg: string | null = null;
        for (const m of l.matchAll(/\x1b\[(38|48|49)(?:;[0-9;]+)?m/g)) {
          if (m[1] === "38") {
            assert.notEqual(m[0], fg, "foreground repeated");
            fg = m[0];
          } else {
            assert.notEqual(m[0], bg, "background repeated");
            bg = m[0];
          }
        }
      }
    }
  });

  it("256 colours use only the cube and the grey ramp (never the themed 0–15)", () => {
    const used = [...renderQueri("256").join("").matchAll(/\x1b\[[34]8;5;(\d+)m/g)].map((m) => Number(m[1]));
    assert.ok(used.length > 0);
    for (const n of used) assert.ok(n >= 16 && n <= 255, `index ${n}`);
    assert.equal(nearest256([0, 0, 0]), 16);
    assert.equal(nearest256([255, 255, 255]), 231);
    assert.equal(nearest256([128, 128, 128]), 244);
  });
});

describe("detectColorLevel", () => {
  const cases: [NodeJS.ProcessEnv, string | undefined, ColorLevel][] = [
    [{ COLORTERM: "truecolor", TERM: "xterm-256color" }, undefined, "truecolor"],
    [{ COLORTERM: "24bit" }, undefined, "truecolor"],
    [{ TERM: "xterm-256color" }, undefined, "256"],
    [{ TERM: "xterm" }, undefined, "none"],
    [{}, undefined, "none"],
    [{ NO_COLOR: "1", COLORTERM: "truecolor" }, undefined, "none"],
    [{ NO_COLOR: "" , TERM: "screen-256color" }, undefined, "256"],
    [{ PI_TRUE_COLOR: "1", TERM: "xterm" }, undefined, "truecolor"],
    [{ PI_TRUE_COLOR: "0", COLORTERM: "truecolor", TERM: "xterm-256color" }, undefined, "256"],
    [{ NO_COLOR: "1" }, "truecolor", "truecolor"],
    [{ COLORTERM: "truecolor" }, "none", "none"],
  ];
  for (const [env, flag, want] of cases) {
    it(`${JSON.stringify(env)} ${flag ?? ""} → ${want}`, () => assert.equal(detectColorLevel(env, flag), want));
  }
});

describe("motion", () => {
  it("12 fps locally in truecolor, 6 over ssh, still otherwise", () => {
    assert.equal(animationFps({}, "truecolor", { tty: true }), 12);
    assert.equal(animationFps({ SSH_CONNECTION: "192.0.2.1 1 192.0.2.2 22" }, "truecolor", { tty: true }), 6);
    assert.equal(animationFps({}, "256", { tty: true }), 0);
    assert.equal(animationFps({}, "none", { tty: true }), 0);
    assert.equal(animationFps({}, "truecolor", { tty: false }), 0);
    assert.equal(animationFps({}, "truecolor", { tty: true, noAnim: true }), 0);
    assert.equal(animationFps({ ERI_NO_ANIM: "1" }, "truecolor", { tty: true }), 0);
  });

  it("the sweep recolours the body only, and ends on the still duck", () => {
    const still = renderQueri("truecolor");
    const mid = renderQueriSweep("truecolor", "dark", 0.5);
    assert.notDeepEqual(mid, still);
    for (const l of mid) assert.equal([...stripAnsi(l)].length, 25);
    // same glyphs everywhere: the silhouette never moves
    assert.deepEqual(mid.map(stripAnsi), still.map(stripAnsi));
    // the outline keeps its colours: every white/black SGR of the still duck is still there
    const outline = (ls: string[]) => ls.join("").match(/\x1b\[[34]8;2;(?:255;255;255|0;0;0)m/g)!.length;
    assert.ok(outline(mid) >= outline(still) * 0.9);
    assert.deepEqual(renderQueriSweep("truecolor", "dark", 1), still);
    assert.deepEqual(renderQueriSweep("none", "dark", 0.5), renderQueri("none"));
  });

  it("the mini-QuERI turns through the orb's colours, two cells per frame", () => {
    const frames = miniQueriFrames("truecolor");
    assert.equal(frames.length, 12);
    assert.equal(new Set(frames).size, 12);
    for (const f of frames) assert.equal(stripAnsi(f), "▟▙");
    assert.deepEqual(miniQueriFrames("none"), []);
    assert.deepEqual(conic(0), [0xf4, 0xb8, 0x60]);
  });
});
