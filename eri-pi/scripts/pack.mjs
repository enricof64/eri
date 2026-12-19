#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
// One installable tarball of the eri CLI with the eri-pi layer bundled inside
// (it is not on a registry yet): `npm install -g ./enricof64-eri-X.tgz`.
// Pi and its dependencies are ordinary dependencies, fetched from npm at
// install time with the versions pinned in cli/package.json.
//
//   npm run build && node scripts/pack.mjs [outdir]   (default: release/)
//
// Also writes latest.json ({version, tarball, sha256, pi, sig}) for `eri update`.
import { execFileSync } from "node:child_process";
import { createHash, createPrivateKey, sign } from "node:crypto";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// Fail before building anything: an unsigned package would be refused by every installed eri.
const keyPath = process.env.ERI_UPDATE_SIGNING_KEY;
if (!keyPath || !existsSync(keyPath)) {
  console.error("ERI_UPDATE_SIGNING_KEY must be the path of the Ed25519 private key (PEM): refusing to build an unsigned release");
  process.exit(1);
}
const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const out = resolve(process.argv[2] ?? join(root, "release"));
const cli = JSON.parse(readFileSync(join(root, "cli/package.json"), "utf8"));
const core = JSON.parse(readFileSync(join(root, "core/package.json"), "utf8"));
for (const d of ["cli/dist/main.js", "core/dist/index.js"]) {
  if (!existsSync(join(root, d))) throw new Error(`${d} missing: run npm run build first`);
}

const stage = mkdtempSync(join(tmpdir(), "eri-pack-"));
try {
  cpSync(join(root, "cli/dist"), join(stage, "dist"), { recursive: true });
  cpSync(join(root, "cli/README.md"), join(stage, "README.md"));
  cpSync(join(root, "../LICENSE"), join(stage, "LICENSE"));
  // the licence texts of what eri is built on (MIT asks for them to travel with the copies): `eri about --license`
  cpSync(join(root, "cli/third-party"), join(stage, "third-party"), { recursive: true });
  const bundled = join(stage, "node_modules", "@enricof64", "eri-pi");
  mkdirSync(bundled, { recursive: true });
  cpSync(join(root, "core/dist"), join(bundled, "dist"), { recursive: true });
  cpSync(join(root, "core/themes"), join(bundled, "themes"), { recursive: true });
  cpSync(join(root, "core/policy"), join(bundled, "policy"), { recursive: true, filter: (p) => !/\.(py|jsonl)$/.test(p) });
  cpSync(join(root, "core/prompts"), join(bundled, "prompts"), { recursive: true });
  cpSync(join(root, "core/agents"), join(bundled, "agents"), { recursive: true });
  cpSync(join(root, "core/templates"), join(bundled, "templates"), { recursive: true });
  // The advisor (SPEC §193, §480): the same vendored pi-advisor ERI Code loads, with its MIT licence
  const advisorSrc = join(root, "../code-sandbox/pi-advisor");
  if (!existsSync(join(advisorSrc, "index.ts"))) throw new Error("code-sandbox/pi-advisor missing");
  cpSync(advisorSrc, join(bundled, "advisor"), { recursive: true, filter: (p) => !/(^|\/)tests(\/|$)/.test(p) });
  // No peerDependencies on the bundled copy: npm counts a bundled package's
  // dependencies as bundled too, and would leave Pi's folders empty. The CLI
  // depends on Pi itself, with the same pins.
  writeFileSync(join(bundled, "package.json"), `${JSON.stringify({ ...core, files: [...core.files, "advisor"], devDependencies: undefined, peerDependencies: undefined }, null, 2)}\n`);
  const manifest = { ...cli, bundleDependencies: [core.name], files: ["dist", "README.md", "LICENSE", "third-party"] };
  writeFileSync(join(stage, "package.json"), `${JSON.stringify(manifest, null, 2)}\n`);
  mkdirSync(out, { recursive: true });
  const name = execFileSync("npm", ["pack", "--pack-destination", out], { cwd: stage, encoding: "utf8" }).trim().split("\n").pop();
  const file = join(out, name);
  const sha256 = createHash("sha256").update(readFileSync(file)).digest("hex");
  const pi = cli.dependencies["@earendil-works/pi-coding-agent"];
  // Ed25519 signature over the same message `eri update` verifies (cli/src/update.ts `updateMessage`). `eri update` refuses
  // an unsigned release, so there is no unsigned build; the private key (PEM) never lives in the repository.
  const message = `eri-update-v1\n${cli.version}\n${name}\n${sha256}\n`;
  const sig = sign(null, Buffer.from(message), createPrivateKey(readFileSync(keyPath))).toString("base64");
  writeFileSync(join(out, "latest.json"), `${JSON.stringify({ version: cli.version, tarball: name, sha256, pi, sig }, null, 2)}\n`);
  console.log(`${file}\nsha256 ${sha256}`);
} finally {
  rmSync(stage, { recursive: true, force: true });
}
