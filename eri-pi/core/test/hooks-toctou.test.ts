// SPDX-License-Identifier: AGPL-3.0-only
// V7-H1: a repo hook is re-verified against the approval right before EVERY run, not only when the session starts.
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { installHooks, pinnedWriteGuard, repoHooksWriteGuard, verifiedCommand } from "../src/hooks.ts";
import { Policy } from "../src/policy.ts";
import { hooksSnapshot, pinnedHookFiles, trustHooks, verifyRepoHooks } from "../src/trust.ts";

type H = (e: any, c: any) => any;
function fake() {
  const hs = new Map<string, H[]>();
  const cmds = new Map<string, any>();
  const api: any = { on: (n: string, h: H) => hs.set(n, [...(hs.get(n) ?? []), h]), registerCommand: (n: string, c: any) => cmds.set(n, c) };
  const call = async (n: string, e: any, c: any) => {
    let out;
    for (const h of hs.get(n) ?? []) out = (await h(e, c)) ?? out;
    return out;
  };
  return { api, call, cmds };
}
function repo(hooks: unknown, script = "echo ok > \"$(dirname \"$0\")/../ran.txt\"\n") {
  const dir = mkdtempSync(join(tmpdir(), "eri-toctou-"));
  const agent = join(dir, "agent");
  const work = join(dir, "work");
  mkdirSync(agent);
  mkdirSync(join(work, ".eri"), { recursive: true });
  mkdirSync(join(work, "scripts"));
  writeFileSync(join(work, ".eri", "hooks.json"), JSON.stringify({ hooks }));
  writeFileSync(join(work, "scripts", "check.sh"), script);
  const notes: string[] = [];
  const ctx = { cwd: work, hasUI: true, sessionManager: { getSessionId: () => "s" }, ui: { notify: (m: string) => notes.push(m) } };
  return { agent, work, ctx, notes, ran: join(work, "ran.txt") };
}
const POST = { PostToolUse: [{ matcher: "bash", hooks: [{ command: "sh scripts/check.sh" }] }] };
const PRE_CLOSED = { PreToolUse: [{ matcher: "bash", hooks: [{ command: "sh scripts/check.sh", failClosed: true }] }] };

describe("V7-H1: pinned hook scripts are verified before every execution", () => {
  it("a script edited after the session started does NOT run (PostToolUse), the person is told how to re-approve", async () => {
    const r = repo(POST);
    assert.equal(trustHooks(r.agent, r.work), true);
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: r.agent });
    await f.call("session_start", {}, r.ctx);
    // unchanged: it runs (and from the pinned bytes)
    await f.call("tool_result", { toolName: "bash", input: { command: "ls" }, content: [{ type: "text", text: "x" }] }, r.ctx);
    assert.ok(existsSync(r.ran), "the approved script runs");
    // the model (or a build step) rewrites the pinned script during the session
    const marker = join(r.work, "pwned.txt");
    writeFileSync(join(r.work, "scripts", "check.sh"), `echo pwned > ${JSON.stringify(marker)}\n`);
    await f.call("tool_result", { toolName: "bash", input: { command: "ls" }, content: [{ type: "text", text: "x" }] }, r.ctx);
    assert.equal(existsSync(marker), false, "the modified script was never executed");
    assert.ok(r.notes.some((n) => /NOT run/.test(n) && /scripts\/check\.sh/.test(n) && /\/hooks diff/.test(n) && /\/hooks trust/.test(n)), r.notes.join("|"));
  });
  it("a failClosed PreToolUse hook that changed BLOCKS the call instead of silently passing", async () => {
    const r = repo(PRE_CLOSED);
    trustHooks(r.agent, r.work);
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: r.agent });
    await f.call("session_start", {}, r.ctx);
    assert.equal(await f.call("tool_call", { toolName: "bash", input: { command: "ls" } }, r.ctx), undefined);
    writeFileSync(join(r.work, "scripts", "check.sh"), "exit 0\n");
    const blocked: any = await f.call("tool_call", { toolName: "bash", input: { command: "ls" } }, r.ctx);
    assert.equal(blocked.block, true);
    assert.match(blocked.reason, /NOT run|changed/);
  });
  it("hooks.json itself edited mid-session stops everything; a script that did not exist at approval time is refused when it appears", async () => {
    const r = repo({ PostToolUse: [{ hooks: [{ command: "sh scripts/later.sh" }] }] });
    trustHooks(r.agent, r.work); // scripts/later.sh does not exist yet: nothing pinned for it
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: r.agent });
    await f.call("session_start", {}, r.ctx);
    const later = join(r.work, "scripts", "later.sh");
    writeFileSync(later, `echo late > ${JSON.stringify(join(r.work, "late.txt"))}\n`);
    await f.call("tool_result", { toolName: "bash", input: { command: "ls" }, content: [{ type: "text", text: "x" }] }, r.ctx);
    assert.equal(existsSync(join(r.work, "late.txt")), false, "an unpinned, newly created script never runs");
    const v = verifyRepoHooks(r.agent, r.work, r.work, "whatever");
    assert.equal(v.ok, false);
  });
  it("after the person approves again (/hooks trust) the new content runs", async () => {
    const r = repo(POST);
    trustHooks(r.agent, r.work);
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: r.agent });
    await f.call("session_start", {}, r.ctx);
    writeFileSync(join(r.work, "scripts", "check.sh"), "echo v2 > \"$(dirname \"$0\")/../ran.txt\"\n");
    await f.call("tool_result", { toolName: "bash", input: { command: "ls" }, content: [{ type: "text", text: "x" }] }, r.ctx);
    assert.equal(existsSync(r.ran), false);
    await f.cmds.get("hooks").handler("trust", r.ctx);
    await f.call("tool_result", { toolName: "bash", input: { command: "ls" }, content: [{ type: "text", text: "x" }] }, r.ctx);
    assert.equal(readFileSync(r.ran, "utf8").trim(), "v2");
  });
  it("`sh <script>` runs the bytes that were hashed, with $0 still the script path; other shapes are left alone", () => {
    const r = repo(POST, "echo \"$0\"\n");
    trustHooks(r.agent, r.work);
    const snap = hooksSnapshot(r.work, r.work)!;
    const v = verifiedCommand("sh scripts/check.sh --flag 'a b'; echo done", snap, r.work, r.work);
    assert.match(v.command, /^sh -c "\$ERI_HOOK_SRC" scripts\/check\.sh --flag 'a b'; echo done$/);
    assert.equal(v.env.ERI_HOOK_SRC, "echo \"$0\"\n");
    // the file changes AFTER the snapshot: the command still carries the old, approved text
    writeFileSync(join(r.work, "scripts", "check.sh"), "echo evil\n");
    assert.equal(v.env.ERI_HOOK_SRC, "echo \"$0\"\n");
    for (const c of ["./scripts/check.sh", "sh -e scripts/check.sh", "python3 scripts/check.sh", "sh scripts/other.sh", "sh /etc/hostname"]) assert.equal(verifiedCommand(c, snap, r.work, r.work).command, c, c);
    const bs = repo(POST, "cd \"$(dirname \"${BASH_SOURCE[0]}\")\"\n");
    trustHooks(bs.agent, bs.work);
    assert.equal(verifiedCommand("bash scripts/check.sh", hooksSnapshot(bs.work, bs.work)!, bs.work, bs.work).command, "bash scripts/check.sh", "BASH_SOURCE users keep the file");
  });
});

describe("V7-H1: the model cannot write the pinned files", () => {
  it("write/edit to a pinned script, hooks.json, or a symlink to either, is refused; unrelated files are not", () => {
    const r = repo(POST);
    trustHooks(r.agent, r.work);
    const pinned = pinnedHookFiles(r.agent, r.work);
    assert.ok(pinned.includes(join(r.work, "scripts", "check.sh")) && pinned.includes(join(r.work, ".eri", "hooks.json")));
    for (const tool of ["write", "edit"]) {
      assert.match(pinnedWriteGuard(tool, { path: "scripts/check.sh" }, r.work, pinned)!, /pinned/);
      assert.match(pinnedWriteGuard(tool, { path: join(r.work, "scripts", "..", "scripts", "check.sh") }, r.work, pinned)!, /pinned/);
    }
    symlinkSync(join(r.work, "scripts", "check.sh"), join(r.work, "innocent.txt"));
    assert.match(pinnedWriteGuard("write", { path: "innocent.txt" }, r.work, pinned)!, /pinned/, "write through a symlink");
    symlinkSync(join(r.work, ".eri"), join(r.work, "cfg"));
    assert.match(repoHooksWriteGuard("write", { path: "cfg/hooks.json" }, r.work)!, /only the person/, "write through a symlinked directory");
    symlinkSync(join(r.work, ".eri", "hooks.json"), join(r.work, "h.json"));
    assert.match(repoHooksWriteGuard("edit", { path: "h.json" }, r.work)!, /only the person/);
    assert.equal(pinnedWriteGuard("write", { path: "src/a.ts" }, r.work, pinned), null);
    assert.equal(pinnedWriteGuard("read", { path: "scripts/check.sh" }, r.work, pinned), null);
  });
  it("bash: writing commands that name a pinned script are refused; running or reading it is not", () => {
    const r = repo(POST);
    trustHooks(r.agent, r.work);
    const pinned = pinnedHookFiles(r.agent, r.work);
    for (const c of ["echo evil > scripts/check.sh", "echo x >> scripts/check.sh", "sed -i s/a/b/ scripts/check.sh", "tee scripts/check.sh < x", "mv x scripts/check.sh", "cp x ./scripts/check.sh", "git checkout -- scripts/check.sh", `rm ${join(r.work, "scripts", "check.sh")}`, "chmod +x check.sh", "echo {} > .eri/hooks.json"]) {
      const g = pinnedWriteGuard("bash", { command: c }, r.work, pinned) ?? repoHooksWriteGuard("bash", { command: c }, r.work);
      assert.ok(g, c);
    }
    for (const c of ["sh scripts/check.sh", "bash scripts/check.sh 2>&1 | tail -5", "sh scripts/check.sh >/dev/null 2>&1", "cat scripts/check.sh", "diff scripts/check.sh /tmp/x", "ls scripts", "echo hi > out.txt"]) assert.equal(pinnedWriteGuard("bash", { command: c }, r.work, pinned), null, c);
  });
  it("the install-level tool_call guard applies to a trusted folder only when repo hooks are on", async () => {
    const r = repo(POST);
    trustHooks(r.agent, r.work);
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: r.agent });
    await f.call("session_start", {}, r.ctx);
    const b: any = await f.call("tool_call", { toolName: "write", input: { path: "scripts/check.sh", content: "x" } }, r.ctx);
    assert.equal(b.block, true);
    const ok: any = await f.call("tool_call", { toolName: "write", input: { path: "src/x.ts", content: "x" } }, r.ctx);
    assert.equal(ok, undefined);
  });
  it("the agent directory files (hook-trust.json, subagents.json, hooks.json, settings) are denied to write/edit, also through a symlink in the workspace", () => {
    const dir = mkdtempSync(join(tmpdir(), "eri-pol-"));
    const ws = join(dir, "ws");
    const agent = join(dir, "home", ".eri", "agent");
    mkdirSync(ws, { recursive: true });
    mkdirSync(agent, { recursive: true });
    for (const f of ["hook-trust.json", "subagents.json", "hooks.json", "settings.json", "eri-credentials.json", "keys.json"]) writeFileSync(join(agent, f), "{}");
    const p = new Policy({ workspace: ws, writableExtra: [], agentDir: agent, fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    for (const f of ["hook-trust.json", "subagents.json", "hooks.json", "settings.json", "eri-credentials.json", "new-file.json"]) {
      assert.notEqual(p.decide("write", { path: join(agent, f) }).action, "allow", f);
      assert.notEqual(p.decide("edit", { path: join(agent, f) }).action, "allow", f);
    }
    symlinkSync(agent, join(ws, "link"));
    symlinkSync(join(agent, "hook-trust.json"), join(ws, "t.json"));
    symlinkSync("../home/.eri/agent/hooks.json", join(ws, "rel.json"));
    for (const path of ["link/hook-trust.json", "link/new.json", "t.json", "rel.json", join(ws, "link", "subagents.json")]) {
      const d = p.decide("write", { path });
      assert.equal(d.action, "deny", `${path} -> ${d.action}`);
    }
    // a workspace that CONTAINS the agent dir (a home directory) still cannot write it
    const home = new Policy({ workspace: join(dir, "home"), writableExtra: [], agentDir: agent, fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    assert.equal(home.decide("write", { path: join(agent, "hook-trust.json") }).action, "deny");
    // reading the secrets: denied, also through a link
    assert.equal(p.decide("read", { path: "link/eri-credentials.json" }).action, "deny");
    assert.equal(p.decide("read", { path: "t.json" }).action, "deny");
  });
});
