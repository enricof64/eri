// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { eriPiRoot } from "./util.ts";

const SCRIPT = join(eriPiRoot(), "core/templates/hooks/stop-verify-tests.mjs");
function run(dir: string, env: NodeJS.ProcessEnv = {}) {
  return spawnSync(process.execPath, [SCRIPT], { input: JSON.stringify({ cwd: dir }), encoding: "utf8", env: { ...process.env, GIT_CEILING_DIRECTORIES: tmpdir(), ...env } });
}
function project(testScript: string) {
  const d = mkdtempSync(join(tmpdir(), "eri-verify-"));
  writeFileSync(join(d, "package.json"), JSON.stringify({ scripts: { test: testScript } }));
  return d;
}

describe("the Stop verify-tests hook (template)", () => {
  it("red tests: exit 2 with the failing tail on stderr", () => {
    const r = run(project("echo BOOM-1; echo BOOM-2 >&2; exit 1"));
    assert.equal(r.status, 2);
    assert.match(r.stderr, /Tests failed \(exit 1\)/);
    assert.match(r.stderr, /BOOM-1/);
    assert.match(r.stderr, /BOOM-2/);
  });
  it("green tests: exit 0 and silent", () => {
    const r = run(project("exit 0"));
    assert.equal(r.status, 0);
    assert.equal(r.stderr, "");
  });
  it("no test command found, or the npm placeholder: exit 0", () => {
    assert.equal(run(mkdtempSync(join(tmpdir(), "eri-verify-"))).status, 0);
    assert.equal(run(project('echo "Error: no test specified" && exit 1')).status, 0);
  });
  it("ERI_VERIFY_CMD overrides; a clean git tree is skipped unless ERI_VERIFY_ALWAYS", () => {
    const d = mkdtempSync(join(tmpdir(), "eri-verify-"));
    const g = (...a: string[]) => spawnSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.test", ...a], { cwd: d });
    g("init", "-q");
    writeFileSync(join(d, "a"), "1");
    g("add", ".");
    g("commit", "-qm", "x");
    assert.equal(run(d, { ERI_VERIFY_CMD: "exit 1" }).status, 0, "clean tree: not run");
    assert.equal(run(d, { ERI_VERIFY_CMD: "exit 1", ERI_VERIFY_ALWAYS: "1" }).status, 2);
    writeFileSync(join(d, "a"), "2");
    assert.equal(run(d, { ERI_VERIFY_CMD: "exit 1" }).status, 2, "dirty tree: run");
  });
  it("a command that outlives its own timeout does not block", () => {
    const r = run(project("sleep 20"), { ERI_VERIFY_TIMEOUT: "5" });
    assert.equal(r.status, 0);
    assert.match(r.stderr, /timed out/);
  });
});
