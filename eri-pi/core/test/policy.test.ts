// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { Policy, applyMode, normpath, shellWords, type Decision } from "../src/policy.ts";
import { eriPiRoot } from "./util.ts";

interface Vector {
  full_access: boolean;
  private_read: boolean;
  tool: string;
  args: Record<string, unknown>;
  want: { action: string; reason: string; scope?: string; no_auto?: boolean };
}

const sandbox = (fullAccess: boolean) =>
  new Policy({
    workspace: "/work",
    writableExtra: ["/tmp"],
    agentDir: "/home/agent/.pi/agent",
    agentDirRefs: ["/home/agent/\\.pi/agent", "\\$HOME/\\.pi/agent", "~/\\.pi/agent"],
    fullAccess,
    writeOutside: "deny",
  });

describe("policy: the shared golden vectors (policy/golden.jsonl, same as code-runner)", () => {
  const vectors = readFileSync(join(eriPiRoot(), "core/policy/golden.jsonl"), "utf8")
    .trim()
    .split("\n")
    .map((l) => JSON.parse(l) as Vector);
  const pols = { false: sandbox(false), true: sandbox(true) };
  it(`decides all ${vectors.length} vectors as policy.py`, () => {
    assert.ok(vectors.length > 200);
    const wrong: string[] = [];
    for (const v of vectors) {
      const d = pols[String(v.full_access) as "true" | "false"].decide(v.tool, v.args, v.private_read);
      const got: Vector["want"] = { action: d.action, reason: d.reason };
      if (d.action === "ask") {
        got.scope = d.scope;
        if (d.noAuto) got.no_auto = true;
      }
      const canon = (o: object) => JSON.stringify(Object.fromEntries(Object.entries(o).sort()));
      if (canon(got) !== canon(v.want)) {
        wrong.push(`${v.full_access ? "full" : "default"}${v.private_read ? "+private" : ""} ${v.tool} ${JSON.stringify(v.args)}: ${JSON.stringify(got)} ≠ ${JSON.stringify(v.want)}`);
      }
    }
    assert.deepEqual(wrong, []);
  });
});

describe("policy on the person's machine", () => {
  const local = new Policy({
    workspace: "/home/alice/src/shop",
    agentDir: "/home/alice/.eri/agent",
    agentDirRefs: ["/home/alice/\\.eri/agent", "\\$HOME/\\.eri/agent", "~/\\.eri/agent"],
    fullAccess: true,
    writeOutside: "ask",
    denyAsAsk: true,
  });

  it("asks before writing outside the project, never writes eri's own credentials", () => {
    assert.equal(local.decide("write", { path: "src/a.ts" }).action, "allow");
    assert.deepEqual(local.decide("edit", { path: "/home/alice/.bashrc" }), { action: "ask", reason: "edit outside the workspace", scope: "external" });
    assert.equal(local.decide("write", { path: "/home/alice/.eri/agent/eri-credentials.json" }).action, "deny");
    assert.equal(local.decide("read", { path: "/home/alice/.eri/agent/eri-credentials.json" }).action, "deny");
    assert.equal(local.decide("bash", { command: "cat ~/.eri/agent/eri-credentials.json" }).action, "deny");
  });

  it("turns the deny list into a question that no mode answers by itself", () => {
    const d = local.decide("bash", { command: "docker ps" });
    assert.deepEqual(d, { action: "ask", reason: "container/host control", scope: "external", noAuto: true });
    for (const m of ["ask", "auto", "bypass"] as const) assert.equal(applyMode(d, m, "bash").action, "ask", m);
  });

  it("network tools and pushes ask; plain commands pass", () => {
    assert.equal(local.decide("bash", { command: "curl https://example.com" }).scope, "external");
    assert.equal(local.decide("bash", { command: "git push" }).reason, "git push");
    assert.equal(local.decide("bash", { command: "npm test" }).action, "allow");
  });
});

describe("policy: symlinks are judged by where they lead", () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "eri-policy-")));
  const ws = join(root, "work");
  const agent = join(root, "home/.eri/agent");
  const outside = join(root, "elsewhere");
  for (const d of [ws, agent, outside]) mkdirSync(d, { recursive: true });
  writeFileSync(join(agent, "token"), "t");
  symlinkSync(outside, join(ws, "out"));
  symlinkSync(agent, join(ws, "cfg"));
  symlinkSync(join(agent, "token"), join(ws, "tok"));
  symlinkSync(join(outside, "ghost.txt"), join(ws, "ghost")); // dangling: write creates the target
  const p = new Policy({ workspace: ws, writableExtra: [], agentDir: agent, fullAccess: true, writeOutside: "ask", denyAsAsk: true });
  const sandbox = new Policy({ workspace: ws, writableExtra: [], agentDir: agent, fullAccess: false, writeOutside: "deny" });

  it("a write through a link to a directory outside the project asks", () => {
    assert.equal(p.decide("write", { path: "src/a.ts" }).action, "allow");
    assert.deepEqual(p.decide("write", { path: "out/new.txt" }), { action: "ask", reason: "write outside the workspace", scope: "external" });
    assert.equal(sandbox.decide("edit", { path: "out/new.txt" }).action, "deny");
    assert.equal(p.decide("write", { path: "ghost" }).action, "ask");
    assert.equal(p.decide("bash", { command: "rm out/x" }).reason, "delete outside the workspace");
  });

  it("a link into the agent directory never reaches its files", () => {
    assert.equal(p.decide("write", { path: "cfg/models.json" }).action, "deny");
    assert.equal(p.decide("edit", { path: "cfg/new/deeper.json" }).action, "deny");
    assert.equal(p.decide("read", { path: "cfg/token" }).action, "deny");
    assert.equal(p.decide("read", { path: "tok" }).action, "deny");
    assert.equal(p.decide("grep", { path: "cfg" }).action, "deny");
  });

  it("cleans up", () => rmSync(root, { recursive: true, force: true }));
});

describe("permission modes", () => {
  const ws: Decision = { action: "ask", reason: "package install", scope: "workspace" };
  const ext: Decision = { action: "ask", reason: "git push", scope: "external" };
  const destr: Decision = { action: "ask", reason: "git history/destructive", scope: "destructive" };
  const ok: Decision = { action: "allow", reason: "", scope: "external" };
  it("Ask asks, Auto approves the workspace only, Bypass everything, Plan reads only", () => {
    assert.equal(applyMode(ws, "ask", "bash").action, "ask");
    assert.equal(applyMode(ws, "auto", "bash").action, "allow");
    assert.equal(applyMode(destr, "auto", "bash").action, "ask");
    assert.equal(applyMode(ext, "auto", "bash").action, "ask");
    assert.equal(applyMode(ext, "bypass", "bash").action, "allow");
    assert.equal(applyMode(ok, "plan", "read").action, "allow");
    assert.equal(applyMode(ok, "plan", "edit").action, "deny");
    assert.equal(applyMode(ok, "plan", "bash").action, "ask");
    assert.equal(applyMode({ action: "deny", reason: "x", scope: "external" }, "bypass", "bash").action, "deny");
  });
});

describe("helpers", () => {
  it("normpath and shell words behave like Python's", () => {
    assert.equal(normpath("/work/a/../b/"), "/work/b");
    assert.equal(normpath(""), ".");
    assert.deepEqual(shellWords(`a 'b c' "d \\" e" f\\ g`), ["a", "b c", 'd " e', "f g"]);
    assert.equal(shellWords("'open"), null);
  });
});

describe("policy: read-only gh on a person's own machine", () => {
  const local = new Policy({ workspace: "/work", writableExtra: [], agentDir: "/home/a/.eri/agent", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
  const bash = (command: string, p = local, priv = false) => p.decide("bash", { command }, priv);

  it("lets viewing and listing through without asking", () => {
    for (const c of ["gh pr view 12", "gh pr view 12 --json title,state,reviews", "gh pr diff 12", "gh pr checks 12", "gh pr list --state open --limit 20", "gh run list --branch main", "gh run view 123456 --log-failed", "gh issue view 7", "gh release list", "gh repo view owner/name"]) {
      assert.equal(bash(c).action, "allow", c);
    }
  });

  it("keeps asking for everything that writes, goes through the shell, or is not plainly read-only", () => {
    for (const c of ["gh pr create --title x", "gh pr merge 12", "gh pr comment 12 -b hi", "gh issue close 7", "gh api repos/o/r/pulls", "gh pr view 12 --web", "gh pr view 12; gh pr merge 12", "gh pr view $(cat x)", "gh pr view 12 | sh", "gh pr view 12 --jq '.title'", "gh auth login", "gh release create v1", "gh pr checkout 12"]) {
      assert.equal(bash(c).action, "ask", c);
    }
  });

  it("asks again once the session has read private data (exfiltration guard), and in the sandbox", () => {
    assert.equal(bash("gh pr view 12", local, true).action, "ask");
    assert.equal(bash("gh pr view 12", sandbox(true)).action, "ask");
  });
});

describe("the system keychain is not the model's to read (SPEC §777)", () => {
  const local = new Policy({ workspace: "/work", writableExtra: [], agentDir: "/home/alice/.eri/agent", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
  it("refuses reading or writing the keychain from a command", () => {
    for (const cmd of [
      "security find-generic-password -s eri-pi -a anthropic -w",
      "security  find-generic-password -ws eri-pi",
      "security dump-keychain -d login.keychain",
      "security -i",
      "echo add-generic-password | security -i",
      "secret-tool lookup service eri-pi account anthropic",
      "secret-tool search --all service eri-pi",
      "kwallet-query -r anthropic kdewallet",
    ]) assert.equal(local.decide("bash", { command: cmd }).action, "deny", cmd);
  });
  it("leaves ordinary commands alone", () => {
    for (const cmd of ["npm audit", "ls security/", "grep -rn security-policy docs", "git log --oneline"]) assert.notEqual(local.decide("bash", { command: cmd }).action, "deny", cmd);
  });
});
