// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { Policy } from "../src/policy.ts";
import { commandDirs } from "../src/index.ts";
import { WORKING_PROMPT, commitTrailersPrompt, withCommitTrailers } from "../src/working.ts";
import { eriPiRoot } from "./util.ts";

describe("the person's own commit rules", () => {
  it("empty by default: nothing is added", () => {
    assert.equal(commitTrailersPrompt(undefined), "");
    assert.equal(commitTrailersPrompt([]), "");
    assert.equal(withCommitTrailers("base", []), "base");
  });
  it("trailers are listed once, as written", () => {
    const p = withCommitTrailers("base", ["A-b: one", " C-d: two "]);
    assert.match(p, /^base\n\nCommit message trailers/);
    assert.match(p, /- A-b: one\n- C-d: two$/);
    assert.equal(withCommitTrailers(p, ["A-b: one", " C-d: two "]), p);
  });
  it("the shared procedure never invents a git identity, and names no personal trailer", () => {
    assert.match(WORKING_PROMPT, /Never invent or set a git identity/);
    assert.match(WORKING_PROMPT, /Never run `git commit` or `git push`[^.]*unless the person asked/);
    // the preference is the person's: nothing of it may be hardcoded in the repository's code or prompts
    const root = eriPiRoot();
    let hits = "";
    try {
      hits = execFileSync("grep", ["-rniE", "signed-off-by|assisted-by|co-authored-by", join(root, "core/src"), join(root, "cli/src"), join(root, "core/prompts")], { encoding: "utf8" });
    } catch {
      hits = "";
    }
    assert.equal(hits, "");
  });
  it("the agent dir's AGENTS.md is readable by the model, the credentials are not", () => {
    const p = new Policy({ workspace: "/w", agentDir: "/h/.eri/agent", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    assert.equal(p.decide("read", { path: "/h/.eri/agent/AGENTS.md" }).action, "allow");
    assert.equal(p.decide("read", { path: "/h/.eri/agent/eri-credentials.json" }).action, "deny");
    assert.equal(p.decide("write", { path: "/h/.eri/agent/AGENTS.md" }).action, "deny");
  });
  it("command folders: only the ones that exist", () => {
    const d = mkdtempSync(join(tmpdir(), "eri-cmds-"));
    try {
      assert.deepEqual(commandDirs(d, join(d, "agent")), []);
      mkdirSync(join(d, ".claude", "commands"), { recursive: true });
      mkdirSync(join(d, "agent", "commands"), { recursive: true });
      assert.deepEqual(commandDirs(d, join(d, "agent")), [join(d, ".claude", "commands"), join(d, "agent", "commands")]);
    } finally {
      rmSync(d, { recursive: true, force: true });
    }
  });
});
