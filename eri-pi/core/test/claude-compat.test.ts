// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { claudeSkillDirs } from "../src/claude-compat.ts";
import { adaptClaudeAgent, loadAgents } from "../src/subagents.ts";
import { setTrusted } from "../src/trust.ts";

function project() {
  const root = mkdtempSync(join(tmpdir(), "eri-claude-"));
  const agent = join(root, "agent");
  const work = join(root, "work");
  mkdirSync(agent);
  mkdirSync(join(work, ".claude", "skills", "deploy"), { recursive: true });
  mkdirSync(join(work, ".claude", "agents"), { recursive: true });
  writeFileSync(join(work, ".claude", "skills", "deploy", "SKILL.md"), "---\nname: deploy\ndescription: d\n---\nsteps");
  writeFileSync(join(work, ".claude", "agents", "reviewer-x.md"), "---\nname: reviewer-x\ndescription: reads code\ntools: Read, Grep, Glob, WebSearch\nmodel: opus\n---\nYou review.");
  writeFileSync(join(work, ".claude", "agents", "fixer.md"), "---\nname: fixer\ndescription: fixes\ntools: Read, Edit, Bash\nmodel: sonnet\n---\nYou fix.");
  return { agent, work };
}

describe(".claude compatibility", () => {
  it("skills and agents of a project load only for a trusted folder", () => {
    const { agent, work } = project();
    assert.deepEqual(claudeSkillDirs(agent, work), []);
    assert.ok(!loadAgents(agent, work).some((a) => a.name === "fixer"));
    setTrusted(agent, work, true);
    assert.deepEqual(claudeSkillDirs(agent, work), [join(work, ".claude", "skills")]);
    assert.ok(loadAgents(agent, work).some((a) => a.name === "fixer"));
  });
  it("Claude's tool names are mapped, unknown ones dropped, the model alias ignored, read-only inferred", () => {
    const { agent, work } = project();
    setTrusted(agent, work, true);
    const by = Object.fromEntries(loadAgents(agent, work).map((a) => [a.name, a]));
    assert.deepEqual(by["reviewer-x"].tools, ["read", "grep", "find"]);
    assert.equal(by["reviewer-x"].readonly, true);
    assert.equal(by["reviewer-x"].model, undefined);
    assert.deepEqual(by.fixer.tools, ["read", "edit", "bash"]);
    assert.equal(by.fixer.readonly, false);
    assert.equal(by.fixer.source, "claude");
    assert.equal(adaptClaudeAgent({ ...by.fixer, tools: ["WebSearch"] }).tools, null, "nothing mappable: all tools of the parent's mode");
  });
  it(".eri/agents replaces a same-named .claude agent", () => {
    const { agent, work } = project();
    setTrusted(agent, work, true);
    mkdirSync(join(work, ".eri", "agents"), { recursive: true });
    writeFileSync(join(work, ".eri", "agents", "fixer.md"), "---\nname: fixer\ndescription: eri fixer\n---\nmine");
    assert.equal(loadAgents(agent, work).find((a) => a.name === "fixer")!.description, "eri fixer");
  });
});
