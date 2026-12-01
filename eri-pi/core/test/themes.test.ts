// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { THEMES_DIR } from "../src/index.ts";
import { eriPiRoot } from "./util.ts";

const piTheme = (kind: string) => {
  const dir = join(eriPiRoot(), "node_modules/@earendil-works/pi-coding-agent/dist/modes/interactive/theme");
  return JSON.parse(readFileSync(join(dir, `${kind}.json`), "utf8"));
};

describe("ERI themes", () => {
  for (const kind of ["dark", "light"]) {
    it(`eri-${kind} has every colour token of Pi's ${kind} theme, and the orb's accent`, () => {
      const eri = JSON.parse(readFileSync(join(THEMES_DIR, `eri-${kind}.json`), "utf8"));
      const pi = piTheme(kind);
      assert.equal(eri.name, `eri-${kind}`);
      assert.equal(eri.appearance, kind);
      assert.deepEqual(Object.keys(eri.colors).sort(), Object.keys(pi.colors).sort());
      assert.equal(eri.colors.accent, "amber");
      assert.match(eri.vars.amber, /^#[0-9A-F]{6}$/i);
    });
  }
});
