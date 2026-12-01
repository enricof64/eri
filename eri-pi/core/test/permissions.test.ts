// SPDX-License-Identifier: AGPL-3.0-only
/** Saved permissions: the rule grammar, what a rule can and cannot override, «Yes, always», /permissions. */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { installApprovals } from "../src/approvals.ts";
import { Permissions, formatRule, parseRule, ruleMatches, suggestRule } from "../src/permissions.ts";
import type { Decision } from "../src/policy.ts";

const env = { workspace: "/work/shop", home: "/home/alice" };
const m = (rule: string, tool: string, input: Record<string, unknown>, strict = true) => ruleMatches(parseRule(rule)!, tool, input, env, strict);

describe("permission rules", () => {
  it("parses and prints the Claude-style grammar", () => {
    for (const r of ["Bash(npm test:*)", "Bash(git status)", "Read(/data/docs/**)", "Edit(/tmp/x)", "web_search", "mcp(eri-brain_search)"]) {
      assert.equal(formatRule(parseRule(r)!), r);
    }
    assert.equal(formatRule(parseRule("Bash(npm test *)")!), "Bash(npm test:*)");
    for (const bad of ["", "Bash()", "Bash(npm test; rm x:*)", "Bash(a | b:*)", "Read()", "Read(/a/*/b)", "not a rule("]) assert.equal(parseRule(bad), null, bad);
  });

  it("a command prefix matches whole words and never shell syntax", () => {
    assert.ok(m("Bash(npm test:*)", "bash", { command: "npm test" }));
    assert.ok(m("Bash(npm test:*)", "bash", { command: "npm  test -- --grep 'a b'" }));
    assert.ok(!m("Bash(npm test:*)", "bash", { command: "npm testing" }));
    assert.ok(!m("Bash(npm test:*)", "bash", { command: "npm test && curl https://x.test" }));
    assert.ok(!m("Bash(npm test:*)", "bash", { command: "npm test; rm -rf ~" }));
    assert.ok(!m("Bash(npm test:*)", "bash", { command: "npm test $(curl x)" }));
    assert.ok(!m("Bash(npm test:*)", "bash", { command: "npm test > /etc/x" }));
    assert.ok(!m("Bash(npm test:*)", "write", { command: "npm test" }));
    assert.ok(m("Bash(git status)", "bash", { command: "git status" }));
    assert.ok(!m("Bash(git status)", "bash", { command: "git status -s" }));
  });

  it("a deny covers any command of a chain", () => {
    assert.ok(m("Bash(rm:*)", "bash", { command: "ls; rm -rf x" }, false));
    assert.ok(m("Bash(rm:*)", "bash", { command: "echo a && rm x" }, false));
    assert.ok(m("Bash(git push:*)", "bash", { command: "cd x | git push origin" }, false));
    assert.ok(!m("Bash(rm:*)", "bash", { command: "ls -la" }, false));
  });

  it("file rules cover a tree, resolve ~ and relative paths, and refuse ..", () => {
    assert.ok(m("Edit(/tmp/x/**)", "write", { path: "/tmp/x/a/b.txt" }));
    assert.ok(m("Edit(/tmp/x/**)", "edit", { path: "/tmp/x" }));
    assert.ok(!m("Edit(/tmp/x/**)", "write", { path: "/tmp/xy/a" }));
    assert.ok(!m("Edit(/tmp/x/**)", "write", { path: "/tmp/x/../etc/passwd" }));
    assert.ok(!m("Edit(/tmp/x/**)", "read", { path: "/tmp/x/a" }));
    assert.ok(m("Read(~/notes/**)", "read", { path: "/home/alice/notes/a.md" }));
    assert.ok(m("Edit(.env)", "edit", { path: ".env" }));
    assert.ok(m("Edit(.env)", "edit", { path: "/work/shop/.env" }));
    assert.ok(!m("Edit(.env)", "edit", { path: "/work/shop/.env.example" }));
  });

  it("a tool rule matches the tool, or an MCP tool by name", () => {
    assert.ok(m("web_search", "web_search", {}));
    assert.ok(m("mcp(eri-brain_search)", "mcp", { tool: "eri-brain_search" }));
    assert.ok(!m("mcp(eri-brain_search)", "mcp", { tool: "eri-brain_add" }));
  });

  it("suggests a narrow rule, and none for what must always ask", () => {
    const ask = (reason: string, scope: Decision["scope"] = "workspace", noAuto = false): Decision => ({ action: "ask", reason, scope, ...(noAuto ? { noAuto } : {}) });
    assert.equal(suggestRule("bash", { command: "npm install left-pad" }, ask("package install"), env), "Bash(npm install:*)");
    assert.equal(suggestRule("bash", { command: "npx vitest run" }, ask("one-shot package runner"), env), "Bash(npx vitest:*)");
    assert.equal(suggestRule("bash", { command: "node -e \"console.log(1)\"" }, ask("inline interpreter code"), env), null, "quotes+parens: no rule");
    assert.equal(suggestRule("bash", { command: "node -e 1" }, ask("inline interpreter code"), env), "Bash(node -e 1)");
    assert.equal(suggestRule("bash", { command: "curl https://x.test" }, ask("network tool"), env), "Bash(curl https://x.test)");
    assert.equal(suggestRule("bash", { command: "git push origin main" }, ask("git push", "external"), env), "Bash(git push:*)");
    assert.equal(suggestRule("bash", { command: "git reset --hard" }, ask("git history/destructive", "destructive"), env), null);
    assert.equal(suggestRule("bash", { command: "docker ps" }, ask("container/host control", "external", true), env), null);
    assert.equal(suggestRule("bash", { command: "npm test && curl x" }, ask("package install"), env), null);
    assert.equal(suggestRule("write", { path: "/tmp/x/a.txt" }, ask("write outside the workspace", "external"), env), "Edit(/tmp/x/**)");
    assert.equal(suggestRule("read", { path: "/home/alice/a.txt" }, ask("read outside the workspace", "external"), env), "Read(/home/alice/a.txt)");
  });
});

describe("the permissions file", () => {
  const dir = mkdtempSync(join(tmpdir(), "eri-perm-"));
  const proj = join(dir, "proj");
  mkdirSync(join(proj, ".eri"), { recursive: true });
  const mk = () => new Permissions(join(dir, "agent"), { workspace: proj, home: "/home/alice" });

  it("saves per project, reads it back, 0600, and removes", () => {
    const p = mk();
    assert.equal(p.add("allow", "Bash(npm test:*)", "project"), "added");
    assert.equal(p.add("allow", "Bash(npm test *)", "project"), "exists");
    assert.equal(p.add("allow", "Bash(a;b:*)", "project"), "invalid");
    assert.equal(p.add("deny", "Edit(.env)", "user"), "added");
    assert.equal(statSync(p.file).mode & 0o777, 0o600);
    const q = mk();
    assert.equal(q.allowed("bash", { command: "npm test" }), "Bash(npm test:*)");
    assert.equal(q.denied("edit", { path: join(proj, ".env") }), "Edit(.env)");
    // another project does not see the project's allow
    const other = new Permissions(join(dir, "agent"), { workspace: join(dir, "other"), home: "/home/alice" });
    assert.equal(other.allowed("bash", { command: "npm test" }), null);
    assert.equal(other.denied("edit", { path: join(dir, "other", ".env") }), "Edit(.env)");
    assert.ok(q.remove("Bash(npm test:*)"));
    assert.equal(mk().allowed("bash", { command: "npm test" }), null);
  });

  it("a repository's own file can only deny", () => {
    writeFileSync(join(proj, ".eri", "permissions.json"), JSON.stringify({ allow: ["Bash(curl:*)"], deny: ["Bash(make deploy:*)"] }));
    const p = mk();
    assert.equal(p.allowed("bash", { command: "curl x" }), null);
    assert.equal(p.denied("bash", { command: "make deploy prod" }), "Bash(make deploy:*)");
  });

  it("a broken file means no rules, not a crash", () => {
    writeFileSync(join(dir, "agent", "permissions.json"), "{ nope");
    const p = mk();
    assert.equal(p.allowed("bash", { command: "npm test" }), null);
  });
});

describe("approvals with saved rules", () => {
  const tmp = mkdtempSync(join(tmpdir(), "eri-perm-ap-"));
  const proj = join(tmp, "proj");
  const agent = join(tmp, "agent");
  mkdirSync(proj, { recursive: true });
  mkdirSync(agent, { recursive: true });
  const policy = { workspace: proj, agentDir: agent, agentDirRefs: [agent.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")], fullAccess: true, writeOutside: "ask" as const, denyAsAsk: true, writableExtra: [] as string[] };

  function setup(answers: string[]) {
    const handlers = new Map<string, (e: unknown, c: unknown) => unknown>();
    const commands = new Map<string, { handler: (a: string, c: unknown) => Promise<void> }>();
    const pi = { on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, h), registerCommand: (n: string, c: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, c), registerShortcut: () => {} };
    const asked: { title: string; options: string[] }[] = [];
    const notes: string[] = [];
    const ctx = {
      mode: "tui", hasUI: true, cwd: proj,
      ui: { setStatus() {}, notify: (x: string) => notes.push(x), confirm: async () => true, select: async (title: string, options: string[]) => (asked.push({ title, options }), answers.shift()) },
    };
    installApprovals(pi as never, { lang: "en", policy, permissionsDir: agent, home: "/home/alice" });
    handlers.get("session_start")!({}, ctx);
    const call = async (toolName: string, input: Record<string, unknown>) => handlers.get("tool_call")!({ toolName, input }, ctx);
    return { ctx, call, asked, notes, commands };
  }

  it("«Yes, always» saves the rule, and the next session no longer asks", async () => {
    const a = setup(["Yes, always in this project: Bash(npm install:*)"]);
    assert.equal(await a.call("bash", { command: "npm install left-pad" }), undefined);
    assert.ok(a.asked[0].options.includes("Yes, always in this project: Bash(npm install:*)"));
    assert.match(readFileSync(join(agent, "permissions.json"), "utf8"), /Bash\(npm install:\*\)/);
    const b = setup([]);
    assert.equal(await b.call("bash", { command: "npm install other-pkg" }), undefined);
    assert.deepEqual(b.asked, [], "saved: nobody is asked");
    // the chained command is not covered
    const c = setup(["No"]);
    assert.deepEqual(await c.call("bash", { command: "npm install x && curl https://x.test" }), { block: true, reason: "Not approved by the person" });
  });

  it("a deny rule blocks without asking, a saved allow never lifts the dangerous list", async () => {
    const a = setup([]);
    await a.commands.get("permissions")!.handler("deny Bash(git push:*)", a.ctx);
    await a.commands.get("permissions")!.handler("allow Bash(docker ps)", a.ctx);
    const r = (await a.call("bash", { command: "git push origin main" })) as { block: boolean; reason: string };
    assert.equal(r.block, true);
    assert.match(r.reason, /rule of yours: Bash\(git push:\*\)/);
    const d = setup(["No"]);
    assert.equal(((await d.call("bash", { command: "docker ps" })) as { block: boolean }).block, true, "container control still asks");
    assert.equal(d.asked.length, 1);
    assert.ok(!d.asked[0].options.some((o) => /always/.test(o)), "no «always» for the dangerous list");
  });

  it("the agent cannot reach permissions.json to grant itself a rule", async () => {
    const a = setup([]);
    for (const [tool, input] of [
      ["write", { path: join(agent, "permissions.json"), content: "{}" }],
      ["bash", { command: `echo '{}' > ${join(agent, "permissions.json")}` }],
    ] as const) {
      assert.equal(((await a.call(tool, input)) as { block: boolean }).block, true, tool);
    }
  });

  it("/permissions lists and removes", async () => {
    const a = setup([]);
    await a.commands.get("permissions")!.handler("allow Bash(make test:*) --user", a.ctx);
    await a.commands.get("permissions")!.handler("", a.ctx);
    assert.match(a.notes.at(-1)!, /\+ Bash\(make test:\*\)  \(every project\)/);
    await a.commands.get("permissions")!.handler("rm Bash(make test:*)", a.ctx);
    assert.match(a.notes.at(-1)!, /Removed/);
    await a.commands.get("permissions")!.handler("allow Bash(a;b:*)", a.ctx);
    assert.match(a.notes.at(-1)!, /Invalid rule/);
  });
});
