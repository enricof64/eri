// SPDX-License-Identifier: MPL-2.0
// The release tarball carries its whole dependency tree (scripts/pack.mjs, scripts/shrinkwrap.mjs): npm ignores an
// npm-shrinkwrap.json inside a tarball installed from a file or URL, so pinning is done by bundling what `npm ci`
// installed from package-lock.json, hash-checked.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { generateKeyPairSync } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

// apps/eri-cli/, whether this runs from cli/test or from the compiled .test-dist/cli/test
let root = dirname(fileURLToPath(import.meta.url));
while (!existsSync(join(root, "scripts/pack.mjs"))) root = dirname(root);
const lock = JSON.parse(readFileSync(join(root, "package-lock.json"), "utf8"));
const cli = JSON.parse(readFileSync(join(root, "cli/package.json"), "utf8"));
const core = JSON.parse(readFileSync(join(root, "core/package.json"), "utf8"));
const mod = (await import(pathToFileURL(join(root, "scripts/shrinkwrap.mjs")).href)) as {
  buildShrinkwrap: (lock: unknown, manifest: unknown, bundled: unknown) => { packages: Record<string, Record<string, unknown>> };
  assertPortable: (sw: unknown) => void;
};
const manifest = { ...cli, bundleDependencies: Object.keys(cli.dependencies) };
const bundledManifest = { ...core, devDependencies: undefined, peerDependencies: undefined };

describe("buildShrinkwrap", () => {
  const sw = mod.buildShrinkwrap(lock, manifest, bundledManifest);
  it("pins every registry package with its URL and integrity hash", () => {
    const entries = Object.entries(sw.packages).filter(([k, e]) => k && !e.inBundle);
    assert.ok(entries.length > 50);
    for (const [k, e] of entries) {
      assert.ok(e.version && e.resolved && e.integrity, `${k} lacks version/resolved/integrity`);
    }
  });
  it("leaves out dev tooling and workspace links, and declares eri-pi bundled", () => {
    assert.equal(sw.packages["node_modules/typescript"], undefined);
    assert.ok(!Object.values(sw.packages).some((e) => e.link));
    assert.equal(sw.packages[`node_modules/${core.name}`]?.inBundle, true);
  });
  it("is portable: no os/cpu-specific package, no unexpected install script", () => {
    mod.assertPortable(sw);
    assert.throws(() => mod.assertPortable({ packages: { "node_modules/x": { os: ["darwin"] } } }), /platform specific/);
    assert.throws(() => mod.assertPortable({ packages: { "node_modules/x": { hasInstallScript: true } } }), /install script/);
  });
  it("refuses a package.json pin that the lock does not match", () => {
    const m = { ...manifest, dependencies: { ...manifest.dependencies, "@earendil-works/pi-tui": "0.0.1" } };
    assert.throws(() => mod.buildShrinkwrap(lock, m, bundledManifest), /pinned to 0\.0\.1/);
  });
});

describe("pack.mjs bundles the dependency tree", () => {
  it("installs the locked versions from the tarball alone: no registry, empty cache", { timeout: 300_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "eri-pack-test-"));
    try {
      const { privateKey } = generateKeyPairSync("ed25519");
      const key = join(dir, "key.pem");
      writeFileSync(key, privateKey.export({ type: "pkcs8", format: "pem" }));
      const out = join(dir, "release");
      const env = { ...process.env, ERI_UPDATE_SIGNING_KEY: key };
      const packed = spawnSync(process.execPath, [join(root, "scripts/pack.mjs"), out], { env, encoding: "utf8" });
      assert.equal(packed.status, 0, packed.stderr);
      const tgz = join(out, `enricof64-eri-${cli.version}.tgz`);
      const prefix = join(dir, "prefix");
      execFileSync("npm", ["install", "-g", "--prefix", prefix, "--cache", join(dir, "cache"), "--registry=http://127.0.0.1:9", "--offline", "--ignore-scripts", "--no-audit", "--no-fund", tgz], { stdio: "pipe" });
      const installed = join(prefix, "lib/node_modules/@enricof64/eri");
      const ws = JSON.parse(readFileSync(join(installed, "node_modules/ws/package.json"), "utf8")).version;
      assert.equal(ws, lock.packages["node_modules/ws"].version);
      assert.ok(existsSync(join(installed, "npm-shrinkwrap.json")));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
