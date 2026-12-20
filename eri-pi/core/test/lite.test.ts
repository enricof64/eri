// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { ERI_PI_VERSION, PI_VERSION, detectLang, normalizeBaseUrl } from "../src/lite.ts";

const HOOK = `
export async function load(url, ctx, next) {
  if (/\\/node_modules\\/@earendil-works\\//.test(url)) { process.stderr.write("LOADED " + url + "\\n"); }
  return next(url, ctx);
}`;
const REGISTER = `import { register } from "node:module"; register("data:text/javascript;base64," + Buffer.from(${JSON.stringify(HOOK)}).toString("base64"));`;

test("the lite entry loads none of Pi, and still knows Pi's version", () => {
  const entry = fileURLToPath(new URL("../src/lite.js", import.meta.url));
  const r = spawnSync(
    process.execPath,
    ["--import", "data:text/javascript," + encodeURIComponent(REGISTER), "--input-type=module", "-e",
      `const m = await import(${JSON.stringify("file://" + entry)}); process.stdout.write(m.PI_VERSION + " " + m.ERI_PI_VERSION);`],
    { encoding: "utf8" },
  );
  assert.equal(r.status, 0, r.stderr);
  assert.doesNotMatch(r.stderr, /LOADED/, "something under lite.ts imports Pi's code: " + r.stderr);
  assert.match(r.stdout, /^\d+\.\d+\.\d+ \d+\.\d+\.\d+/);
});

test("Pi's version without loading Pi equals the one Pi reports", async () => {
  const pi = await import("@earendil-works/pi-coding-agent");
  assert.equal(PI_VERSION, pi.VERSION);
  assert.match(ERI_PI_VERSION, /^\d+\.\d+\.\d+/);
  assert.equal(typeof detectLang, "function");
  assert.equal(typeof normalizeBaseUrl, "function");
});
