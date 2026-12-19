// SPDX-License-Identifier: MPL-2.0
// `scripts/pack.mjs` never builds an unsigned release: `eri update` would refuse it anyway.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

const pack = fileURLToPath(new URL("../../scripts/pack.mjs", import.meta.url));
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
