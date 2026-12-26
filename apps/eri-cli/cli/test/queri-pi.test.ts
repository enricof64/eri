// SPDX-License-Identifier: MPL-2.0
/** SPEC §481: what Pi's name looks like to a person using eri, and the credit that must stay. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readlinkSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { eriPiRoot, repoRoot } from "../../core/test/util.ts";
import { aboutText, licenseTexts } from "../src/about.ts";
import { parseEriArgs } from "../src/args.ts";
import { engineHelp } from "../src/help.ts";
import { adoptEriIdentity, buildRuntimeDir, identityManifest, piPackageDir } from "../src/identity.ts";

const tmp: string[] = [];
const fresh = () => {
  const d = mkdtempSync(join(tmpdir(), "eri-qp-"));
  tmp.push(d);
  return d;
};
after(() => tmp.forEach((d) => rmSync(d, { recursive: true, force: true })));

function fakePi(): string {
  const d = fresh();
  writeFileSync(join(d, "package.json"), JSON.stringify({ name: "@earendil-works/pi-coding-agent", version: "9.9.9", piConfig: { configDir: ".pi" }, license: "MIT" }));
  mkdirSync(join(d, "dist"));
  mkdirSync(join(d, "node_modules"));
  writeFileSync(join(d, "README.md"), "pi readme");
  return d;
}

describe("the identity directory", () => {
  it("is Pi's package.json with only piConfig changed, and links to everything else", () => {
    const pi = fakePi();
    const agent = fresh();
    const dir = buildRuntimeDir(agent, pi)!;
    assert.equal(dir, join(agent, ".runtime"));
    const m = JSON.parse(readFileSync(join(dir, "package.json"), "utf8"));
    assert.deepEqual(m, { name: "@earendil-works/pi-coding-agent", version: "9.9.9", license: "MIT", piConfig: { configDir: ".eri", name: "eri" } });
    assert.ok(lstatSync(join(dir, "dist")).isSymbolicLink());
    assert.equal(readlinkSync(join(dir, "README.md")), join(pi, "README.md"));
    assert.ok(lstatSync(join(dir, "node_modules")).isSymbolicLink(), "the layout mirrors Pi's own, nested dependencies included");
  });
  it("is rebuilt when Pi is updated and left alone when it is current", () => {
    const pi = fakePi();
    const agent = fresh();
    const dir = buildRuntimeDir(agent, pi)!;
    const before = lstatSync(join(dir, "package.json")).ino;
    assert.equal(buildRuntimeDir(agent, pi), dir);
    assert.equal(lstatSync(join(dir, "package.json")).ino, before);
    writeFileSync(join(pi, "package.json"), JSON.stringify({ name: "@earendil-works/pi-coding-agent", version: "9.9.10" }));
    buildRuntimeDir(agent, pi);
    assert.equal(JSON.parse(readFileSync(join(dir, "package.json"), "utf8")).version, "9.9.10");
  });
  it("sets PI_PACKAGE_DIR and the agent dir variable, and drops a person's own PI_PACKAGE_DIR", () => {
    const pi = fakePi();
    const home = fresh();
    const env: NodeJS.ProcessEnv = { HOME: home, PI_PACKAGE_DIR: "/somewhere/else" };
    assert.equal(adoptEriIdentity(env, pi), join(home, ".eri", "agent", ".runtime"));
    assert.equal(env.PI_PACKAGE_DIR, join(home, ".eri", "agent", ".runtime"));
    assert.equal(env.ERI_CODING_AGENT_DIR, join(home, ".eri", "agent"));
  });
  it("fails soft: no Pi found, or an unwritable agent dir, leaves Pi under its own name", () => {
    const env: NodeJS.ProcessEnv = { HOME: fresh(), PI_PACKAGE_DIR: "/x" };
    assert.equal(adoptEriIdentity(env, null), null);
    assert.equal(env.PI_PACKAGE_DIR, undefined);
    const file = join(fresh(), "afile");
    writeFileSync(file, "x");
    assert.equal(adoptEriIdentity({ HOME: fresh(), ERI_CODING_AGENT_DIR: join(file, "sub") }, fakePi()), null);
  });
  it("finds the real Pi of this install", () => {
    const d = piPackageDir();
    assert.ok(d && JSON.parse(readFileSync(join(d, "package.json"), "utf8")).name === "@earendil-works/pi-coding-agent");
    assert.equal(identityManifest({}).piConfig && (identityManifest({}).piConfig as { name: string }).name, "eri");
  });
});

describe("help", () => {
  it("drops Pi's title and its `update`, nothing else", () => {
    const pi = "eri - AI coding assistant with read, bash, edit, write tools\n\nCommands:\n  eri install <source> [-l]  Install\n  eri update [source|self|pi]   Update pi\n  eri list   List\n";
    assert.equal(engineHelp(pi), "\nCommands:\n  eri install <source> [-l]  Install\n  eri list   List\n");
  });
  it("is parsed as eri's own: about, about --license, --version --verbose", () => {
    assert.equal(parseEriArgs(["about"]).command, "about");
    assert.equal(parseEriArgs(["about", "--license"]).license, true);
    assert.equal(parseEriArgs(["about", "--nope"]).error, "--nope");
    const v = parseEriArgs(["--version", "--verbose"]);
    assert.deepEqual([v.command, v.verbose, v.piArgs], ["version", true, []]);
  });
});

describe("the credit", () => {
  it("names Pi, its version, its licence and holder, and the advisor", () => {
    for (const lang of ["it", "en"] as const) {
      const t = aboutText({ eriVersion: "1.2.3", eriPiVersion: "1.2.3", piVersion: "9.9.9" }, lang);
      assert.match(t, /Pi 9\.9\.9/);
      assert.match(t, /MIT/);
      assert.match(t, /Earendil Works/);
      assert.match(t, /Mario Zechner/);
      assert.match(t, /github\.com\/enricof64\/eri/);
      assert.match(t, /github\.com\/earendil-works\/pi/);
      assert.match(t, /pi-advisor.*RimuruW/);
    }
  });
  it("ships the licence texts, and they are the real ones", () => {
    const all = licenseTexts(join(eriPiRoot(), "cli", "third-party"))!;
    assert.match(all, /Copyright \(c\) 2025 Mario Zechner/);
    assert.match(all, /Copyright \(c\) 2026 RimuruW/);
    assert.match(all, /Permission is hereby granted, free of charge/);
    assert.equal(licenseTexts(join(fresh(), "none")), null);
  });
  it("is in THIRD_PARTY_NOTICES.md with the holder, and pack.mjs ships third-party/", () => {
    const notices = readFileSync(join(repoRoot(), "THIRD_PARTY_NOTICES.md"), "utf8");
    assert.match(notices, /Mario Zechner/);
    assert.match(notices, /eri about/);
    assert.match(readFileSync(join(eriPiRoot(), "scripts/pack.mjs"), "utf8"), /third-party/);
  });
});

function eri(args: string[], env: NodeJS.ProcessEnv = {}) {
  const home = fresh();
  return new Promise<{ code: number | null; out: string; err: string; home: string }>((resolve, reject) => {
    const c = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], { env: { PATH: process.env.PATH, HOME: home, PI_SKIP_VERSION_CHECK: "1", ...env } });
    let out = "";
    let err = "";
    c.stdout.on("data", (d: Buffer) => (out += d));
    c.stderr.on("data", (d: Buffer) => (err += d));
    c.on("error", reject);
    c.on("close", (code) => resolve({ code, out, err, home }));
    c.stdin.end();
  });
}

describe("eri (built): what a person sees", { timeout: 120_000 }, () => {
  it("--help needs no login, speaks of eri and not of pi, and keeps the credit out of the title", async () => {
    const r = await eri(["--help"]);
    assert.equal(r.code, 0, r.err);
    assert.match(r.out.split("\n")[0], /^eri \d+\.\d+\.\d+: ERI Code in your terminal\.$/);
    assert.doesNotMatch(r.out.split("\n")[0], /Pi/);
    assert.match(r.out, /\n {2}eri install <source>/);
    assert.match(r.out, /eri about/);
    assert.doesNotMatch(r.out, /AI coding assistant with read, bash/);
    // the only «pi» left are Pi's own environment variables (their names, and the line that describes one)
    for (const line of r.out.split("\n").filter((l) => !/^\s+PI_[A-Z_]+\s/.test(l))) assert.doesNotMatch(line.replace(/\bPI_[A-Z_]+/g, "").replace(/https?:\/\/\S+/g, ""), /\bpi\b/i, line);
  });
  it("about and --version --verbose carry the credit; about --license prints the texts", async () => {
    const a = await eri(["about"]);
    assert.equal(a.code, 0, a.err);
    assert.match(a.out, /Built on Pi \d+\.\d+\.\d+ \(https:\/\/github\.com\/earendil-works\/pi\), MIT licence/);
    const v = await eri(["--version", "--verbose"]);
    assert.match(v.out, /^eri \d+\.\d+\.\d+ \(eri-pi .*\) · Pi \d+\.\d+\.\d+ \(MIT, earendil-works\/pi\)\n\neri /);
    assert.match(v.out, /Earendil Works/);
    const l = await eri(["about", "--license"]);
    assert.equal(l.code, 0, l.err);
    assert.match(l.out, /Copyright \(c\) 2025 Mario Zechner/);
  });
  it("starts Pi under the name eri in eri's folder: no ~/.pi, a ~/.eri/agent/.runtime", async () => {
    const r = await eri(["about"]);
    assert.ok(existsSync(join(r.home, ".eri", "agent", ".runtime", "package.json")));
    assert.ok(!existsSync(join(r.home, ".pi")));
    // a person's own PI_CODING_AGENT_DIR and PI_PACKAGE_DIR are not ours
    const own = fresh();
    const s = await eri(["about"], { PI_CODING_AGENT_DIR: own, PI_PACKAGE_DIR: own });
    assert.equal(s.code, 0, s.err);
    assert.ok(!existsSync(join(own, "sessions")));
  });
});
