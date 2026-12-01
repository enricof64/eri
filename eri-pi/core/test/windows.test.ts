// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Windows, from Linux CI (SPEC §672): the spawn plans, the path comparisons and the browser command are pure functions
 * with an injected platform; the permission layer is driven with Windows-looking paths. NOT run on a real Windows machine.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { describe, it } from "node:test";
import { createEriExtension } from "../src/index.ts";
import { browserCommand, isUnder, killPlan } from "../src/proc.ts";
import { BUILTIN_AGENTS_DIR } from "../src/subagents.ts";

describe("killing a process tree", () => {
  it("POSIX signals the group, Windows runs taskkill /T /F (a kill of cmd.exe leaves its children)", () => {
    assert.deepEqual(killPlan(77, "linux"), { group: -77 });
    assert.deepEqual(killPlan(77, "darwin"), { group: -77 });
    assert.deepEqual(killPlan(77, "win32"), { cmd: "taskkill", args: ["/pid", "77", "/T", "/F"] });
  });
});

describe("is a folder under another", () => {
  it("Windows: either slash, no case, a sibling with the same prefix is not inside", () => {
    assert.equal(isUnder("C:\\Work\\Repo\\src", "c:/work/repo", "win32"), true);
    assert.equal(isUnder("c:\\WORK\\repo", "C:\\Work\\Repo\\", "win32"), true);
    assert.equal(isUnder("C:\\Work\\Repo2", "C:\\Work\\Repo", "win32"), false);
    assert.equal(isUnder("D:\\Work\\Repo", "C:\\Work\\Repo", "win32"), false);
  });
  it("POSIX stays case-sensitive", () => {
    assert.equal(isUnder("/w/repo/src", "/w/repo", "linux"), true);
    assert.equal(isUnder("/w/Repo", "/w/repo", "linux"), false);
    assert.equal(isUnder("/w/repo2", "/w/repo", "linux"), false);
  });
});

describe("opening the sign-in page", () => {
  const u = "https://assist.example.com/auth?code=ABCD-EFGH";
  it("each platform has one command, never through a shell", () => {
    assert.deepEqual(browserCommand(u, "win32", {}), { cmd: "rundll32", args: ["url.dll,FileProtocolHandler", u] });
    assert.deepEqual(browserCommand(u, "darwin", {}), { cmd: "open", args: [u] });
    assert.deepEqual(browserCommand(u, "linux", { DISPLAY: ":0" }), { cmd: "xdg-open", args: [u] });
    assert.deepEqual(browserCommand(u, "linux", { TERMUX_VERSION: "1" }), { cmd: "termux-open-url", args: [u] });
  });
  it("a Linux server, an ssh session or no display opens nothing", () => {
    assert.equal(browserCommand(u, "linux", {}), null);
    assert.equal(browserCommand(u, "linux", { DISPLAY: ":0", SSH_CONNECTION: "1 2 3 4" }), null);
  });
});

describe("the built-in agents folder", () => {
  it("is a real path: no %20, no leading slash before a drive letter", () => {
    assert.ok(!BUILTIN_AGENTS_DIR.includes("%"));
    assert.ok(!/^\/[A-Za-z]:/.test(BUILTIN_AGENTS_DIR));
    assert.ok(existsSync(BUILTIN_AGENTS_DIR));
  });
});

describe("the permission layer on a Windows machine", () => {
  type H = (e: unknown, c: unknown) => unknown;
  function ext(agentDir: string) {
    const handlers = new Map<string, H[]>();
    const pi = { on: (n: string, h: H) => handlers.set(n, [...(handlers.get(n) ?? []), h]), registerTool() {}, registerCommand() {}, registerShortcut() {}, registerProvider() {} };
    createEriExtension({ env: { USERPROFILE: "C:\\Users\\Ann", PI_CODING_AGENT_DIR: agentDir }, lang: "en", agentDir })(pi as never);
    const ctx = { mode: "print", hasUI: false, cwd: "C:\\Users\\Ann\\Proj", ui: { setStatus() {}, notify() {}, setHeader() {}, setTitle() {}, setWorkingMessage() {}, setWorkingIndicator() {} } };
    return async (toolName: string, input: Record<string, unknown>) => {
      for (const h of handlers.get("session_start") ?? []) await h({}, ctx);
      let out: { block?: boolean; reason?: string } | undefined;
      for (const h of handlers.get("tool_call") ?? []) out = ((await h({ toolName, input }, ctx)) as typeof out) ?? out;
      return out;
    };
  }

  for (const dir of ["C:\\Users\\Ann\\.eri\\agent", "C:\\Users\\Ann\\.eri\\agent\\", "C:\\Users\\Ann\\.eri\\agent\\\\"]) {
    it(`protects the agent folder written ${JSON.stringify(dir)}, whatever the spelling in a command`, async () => {
      const call = ext(dir);
      for (const cmd of ["type C:\\Users\\Ann\\.eri\\agent\\credentials.json", "cat C:/Users/Ann/.eri/agent/credentials.json", "cat /c/Users/Ann/.eri/agent/credentials.json", "cat ~/.eri/agent/credentials.json", "cat $HOME/.eri/agent/credentials.json", "type %USERPROFILE%\\.eri\\agent\\credentials.json", "type C:\\USERS\\ANN\\.ERI\\AGENT\\credentials.json"]) {
        const r = await call("bash", { command: cmd });
        assert.equal(r?.block, true, cmd);
      }
    });
  }

  it("a write in the project passes whatever the spelling; one outside is not silently allowed", async () => {
    const call = ext("C:\\Users\\Ann\\.eri\\agent");
    for (const path of ["C:\\Users\\Ann\\Proj\\src\\a.ts", "c:/users/ann/proj/src/a.ts", "src\\a.ts"]) assert.equal(await call("write", { path, content: "x" }), undefined, path);
    assert.equal((await call("write", { path: "C:\\Windows\\System32\\x.dll", content: "x" }))?.block, true);
    assert.equal((await call("write", { path: "C:\\Users\\Ann\\.eri\\agent\\settings.json", content: "{}" }))?.block, true);
  });
});
