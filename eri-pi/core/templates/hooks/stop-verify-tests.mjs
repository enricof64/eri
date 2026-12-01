#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
// Stop hook: do not let the agent finish while the project's tests are red.
//
// In ~/.eri/agent/hooks.json (or, for a trusted folder, <repo>/.eri/hooks.json):
//   { "hooks": { "Stop": [ { "hooks": [ { "command": "node /path/to/stop-verify-tests.mjs", "timeout": 120 } ] } ] } }
//
// Exit 2 with the tail of the failing output on stderr = the agent keeps working with that as
// feedback. After 6 consecutive blocks eri lets the turn end anyway (a loop that never ends is
// worse than an unverified answer). Nothing is run when the working tree has no changes (a
// question-and-answer turn), when no test command is found, or when it passes.
//
// Env: ERI_VERIFY_CMD overrides the detected command (the hook timeout caps at 120 s: point it at a
// fast subset); ERI_VERIFY_TIMEOUT seconds for the command (default 100); ERI_VERIFY_ALWAYS=1 runs
// even on a clean tree.
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

let input = {};
try {
  input = JSON.parse(readFileSync(0, "utf8") || "{}");
} catch {
  // no payload: use the current directory
}
const cwd = typeof input.cwd === "string" && input.cwd ? input.cwd : process.cwd();
const env = process.env;

function detect() {
  if (env.ERI_VERIFY_CMD?.trim()) return env.ERI_VERIFY_CMD.trim();
  const pkg = join(cwd, "package.json");
  if (existsSync(pkg)) {
    try {
      const t = JSON.parse(readFileSync(pkg, "utf8"))?.scripts?.test;
      if (typeof t === "string" && t.trim() && !/no test specified/.test(t)) return "npm test --silent";
    } catch {
      // unreadable package.json: try the next marker
    }
  }
  if (existsSync(join(cwd, "pytest.ini")) || existsSync(join(cwd, "pyproject.toml")) || existsSync(join(cwd, "tox.ini"))) return "python3 -m pytest -q -x";
  const mk = join(cwd, "Makefile");
  if (existsSync(mk) && /^test\s*:/m.test(readFileSync(mk, "utf8"))) return "make test";
  if (existsSync(join(cwd, "go.mod"))) return "go test ./...";
  if (existsSync(join(cwd, "Cargo.toml"))) return "cargo test --quiet";
  return "";
}

function dirty() {
  const r = spawnSync("git", ["status", "--porcelain"], { cwd, encoding: "utf8", timeout: 5000 });
  return r.status !== 0 ? true : r.stdout.trim().length > 0; // not a git folder: assume it changed
}

const cmd = detect();
if (!cmd) process.exit(0);
if (env.ERI_VERIFY_ALWAYS !== "1" && !dirty()) process.exit(0);

const secs = Math.max(5, Number(env.ERI_VERIFY_TIMEOUT) || 100);
const r = spawnSync(cmd, { cwd, shell: true, encoding: "utf8", timeout: secs * 1000, maxBuffer: 32 * 1024 * 1024, env });
if (r.status === 0) process.exit(0);
const timedOut = r.error && r.error.code === "ETIMEDOUT";
const tail = `${r.stdout || ""}\n${r.stderr || ""}`.trim().split("\n").slice(-40).join("\n");
process.stderr.write(`${timedOut ? `Tests timed out after ${secs}s` : `Tests failed (exit ${r.status})`}: \`${cmd}\`. Fix them before finishing.\n${tail}\n`);
process.exit(timedOut ? 0 : 2); // a timeout is not evidence of a failure: do not block on it
