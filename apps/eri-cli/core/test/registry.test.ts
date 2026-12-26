// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import "../src/modules.ts";
import { installModules, modulesOf, registerModule } from "../src/registry.ts";

describe("module registry (SPEC §791)", () => {
  it("the guards phase is checkpoints, loop guard, hooks, tool-call repair, in that order (before the approvals)", () => {
    assert.deepEqual(modulesOf("guards").map((m) => m.name), ["checkpoints", "loopguard", "hooks", "toolfix"]);
  });
  it("a module registers once; installModules runs a phase in order with the context", () => {
    const seen: string[] = [];
    registerModule({ name: "t-b", phase: "guards", order: 999, install: (c) => void seen.push(`b:${c.lang}`) });
    registerModule({ name: "t-a", phase: "guards", order: 998, install: (c) => void seen.push(`a:${c.lang}`) });
    assert.throws(() => registerModule({ name: "t-a", phase: "guards", order: 1, install: () => {} }), /twice/);
    const handlers: string[] = [];
    const pi = { on: (n: string) => handlers.push(n), registerCommand: () => {}, registerTool: () => {} } as never;
    installModules("guards", { pi, o: {}, lang: "en", env: { ERI_NO_LOOPGUARD: "1" }, agentDir: "/nonexistent-agent-dir" });
    assert.deepEqual(seen, ["a:en", "b:en"]);
    assert.ok(handlers.includes("message_end"), "toolfix installed");
  });
});

describe("module registry: the session phase", () => {
  it("lists the session modules in order (untrusted, advisor hints, web, .claude files, docs, security review, scheduler, project rules)", () => {
    assert.deepEqual(modulesOf("session").map((m) => m.name), ["untrusted", "advisor-hints", "web", "claude-compat", "docs", "security-review", "scheduler", "project-rules"]);
  });
});
