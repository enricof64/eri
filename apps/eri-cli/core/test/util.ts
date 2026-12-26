// SPDX-License-Identifier: MPL-2.0
/** Test helpers: repository paths and text snapshots. Tests run compiled from .test-dist. */
import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

/** The apps/eri-cli/ directory (found from this file, compiled or not). */
export function eriPiRoot(): string {
  let dir = dirname(fileURLToPath(import.meta.url));
  while (!existsSync(join(dir, "tsconfig.base.json"))) {
    const up = dirname(dir);
    if (up === dir) throw new Error("eri-pi root not found");
    dir = up;
  }
  return dir;
}

export const repoRoot = (): string => dirname(dirname(eriPiRoot()));

// eslint-disable-next-line no-control-regex
const ANSI = /\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g;
export const stripAnsi = (s: string): string => s.replace(ANSI, "");

/** Escapes made visible, so a snapshot shows exactly which SGR sequences are written. */
export const showEscapes = (s: string): string => s.replace(/\x1b/g, "⎋");

/**
 * Compares `actual` with core/test/__snapshots__/<name>.txt (or cli/…). A
 * missing snapshot is written, except in CI, where it fails; UPDATE_SNAPSHOTS=1
 * rewrites them all after a deliberate change.
 */
export function matchSnapshot(pkg: "core" | "cli", name: string, actual: string): void {
  const file = join(eriPiRoot(), pkg, "test", "__snapshots__", `${name}.txt`);
  if (process.env.UPDATE_SNAPSHOTS === "1" || (!existsSync(file) && !process.env.CI)) {
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, actual);
    return;
  }
  assert.ok(existsSync(file), `snapshot ${pkg}/test/__snapshots__/${name}.txt missing (run with UPDATE_SNAPSHOTS=1)`);
  assert.equal(actual, readFileSync(file, "utf8"), `snapshot ${name} differs (UPDATE_SNAPSHOTS=1 after a deliberate change)`);
}
