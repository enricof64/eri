// SPDX-License-Identifier: MPL-2.0
// `scripts/pack.mjs` never builds an unsigned release: `eri update` would refuse it anyway.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

// The test runs from the sources (cli/test) and from the compiled copy (.test-dist/cli/test): walk up to the package that has scripts/pack.mjs.
const findPack = (): string => {
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    const f = join(dir, "scripts", "pack.mjs");
    if (existsSync(f)) return f;
    const up = dirname(dir);
    if (up === dir) throw new Error("scripts/pack.mjs not found above " + dirname(fileURLToPath(import.meta.url)));
    dir = up;
  }
};
const pack = findPack();
const run = (env: Record<string, string>) => spawnSync(process.execPath, [pack, "/nonexistent-out"], { env: { PATH: process.env.PATH ?? "", ...env }, encoding: "utf8" });

describe("pack.mjs signing key", () => {
  it("refuses to build without ERI_UPDATE_SIGNING_KEY", () => {
    const r = run({});
    assert.equal(r.status, 1);
    assert.match(r.stderr, /unsigned release/);
  });
  it("refuses a key path that does not exist", () => {
    const r = run({ ERI_UPDATE_SIGNING_KEY: "/nonexistent/key.pem" });
    assert.equal(r.status, 1);
    assert.match(r.stderr, /unsigned release/);
  });
});
