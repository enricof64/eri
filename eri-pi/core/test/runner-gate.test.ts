/**
 * The runner entry (src/runner/gate.ts), loaded by Pi in the ERI Code
 * sandbox: it registers the policy hook and the host/graph tools, and blocks
 * a call when the runner gives no usable answer (fail closed).
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import gate, { hostHints } from "../src/runner/gate.ts";
import { createRequire } from "node:module";

function fakePi() {
  const on = new Map<string, (e: unknown, ctx: unknown) => Promise<unknown>>();
  const tools: string[] = [];
  return {
    api: { on: (n: string, h: (e: unknown, ctx: unknown) => Promise<unknown>) => on.set(n, h), registerTool: (t: { name: string }) => tools.push(t.name) },
    on,
    tools,
  };
}

const ctxAnswering = (answer: string | undefined, asked: [string, string][] = []) => ({
  ui: {
    input: async (title: string, payload: string) => {
      asked.push([title, payload]);
      if (answer === undefined) throw new Error("no runner");
      return answer;
    },
  },
});

describe("runner gate", () => {
  it("registers the policy hook, the host tools and the graph tools", () => {
    const pi = fakePi();
    gate(pi.api);
    assert.ok(pi.on.has("tool_call"));
    assert.deepEqual(pi.tools.filter((t) => t.startsWith("host_")), ["host_ls", "host_read", "host_write", "host_exec"]);
    assert.ok(pi.tools.includes("graph_query") && pi.tools.includes("coding_sessions"));
  });

  it("asks the runner with the exact command and obeys its answer, fail-closed", async () => {
    const pi = fakePi();
    gate(pi.api);
    const call = pi.on.get("tool_call")!;
    const asked: [string, string][] = [];
    const cmd = `echo ${"x".repeat(70000)}`;
    assert.equal(await call({ toolName: "bash", input: { command: cmd } }, ctxAnswering('{"allow": true}', asked)), undefined);
    assert.equal(asked[0][0], "eri.policy");
    assert.equal(JSON.parse(asked[0][1]).args.command, cmd, "bash is never clipped");
    assert.deepEqual(await call({ toolName: "write", input: { path: "a", content: "secret" } }, ctxAnswering('{"allow": false, "reason": "no"}', asked)), {
      block: true,
      reason: "no",
      terminate: false,
    });
    assert.deepEqual(JSON.parse(asked[1][1]), { tool: "write", args: { path: "a" } }, "file contents never leave");
    for (const answer of [undefined, "not json", "{}"]) {
      const r = (await call({ toolName: "read", input: { path: "a" } }, ctxAnswering(answer))) as { block: boolean; reason: string };
      assert.equal(r.block, true);
      assert.match(r.reason, /fail-closed/);
    }
  });
});

// Host platform profile (ERI_HOST_PLATFORM, policy/platforms.json): only the
// wording of the host tools changes. `unraid` is the reference installation and
// must keep EXACTLY the text it had before the profiles (#378).
const UNRAID_BEFORE = {
  host_ls: "List a directory on the ERI server (Unraid host). Paths are relative to the server root (e.g. '/boot/config'). Instant, no approval.",
  host_read_path: "server file path, e.g. '/boot/config/plugins/compose.manager/projects/second_brain/docker-compose.yml'",
  host_exec: "Run a shell command on the server as root (sh -c) — e.g. docker restart/logs/ps, reading logs, checking why a service is down. REQUIRES PHONE APPROVAL from the owner before it runs: prefer one well-scoped command over many. It runs directly on the host (host network, host docker CLI, real paths like /etc/hosts or /mnt/cache/appdata/...); the result header names the environment (a legacy setup says 'server root = /host': then prefix server paths with /host). Avoid heavy or parallel I/O on /mnt/user (FUSE): use /mnt/cache/... paths.",
};

function toolsUnder(platform: string | undefined) {
  const prev = process.env.ERI_HOST_PLATFORM;
  if (platform === undefined) delete process.env.ERI_HOST_PLATFORM;
  else process.env.ERI_HOST_PLATFORM = platform;
  const tools = new Map<string, any>();
  try {
    gate({ on: () => undefined, registerTool: (t: any) => tools.set(t.name, t) });
  } finally {
    if (prev === undefined) delete process.env.ERI_HOST_PLATFORM;
    else process.env.ERI_HOST_PLATFORM = prev;
  }
  return tools;
}

describe("runner gate: host platform profile", () => {
  it("keeps the unraid wording exactly as before the profiles", () => {
    const t = toolsUnder("unraid");
    assert.equal(t.get("host_ls").description, UNRAID_BEFORE.host_ls);
    assert.equal(t.get("host_read").parameters.properties.path.description, UNRAID_BEFORE.host_read_path);
    assert.equal(t.get("host_exec").description, UNRAID_BEFORE.host_exec);
  });

  it("says nothing about Unraid paths by default, and on an unknown value", () => {
    for (const p of [undefined, "", "generic", "unraid-typo", "strict"]) {
      const t = toolsUnder(p);
      const text = ["host_ls", "host_read", "host_write", "host_exec"].map((n) => JSON.stringify(t.get(n))).join("\n");
      assert.ok(!/\/mnt|\/boot\/config|unraid|jarvis/i.test(text), String(p));
    }
  });

  it("the built-in fallback is the generic profile of the shared file", () => {
    const data = createRequire(import.meta.url)("../policy/platforms.json");
    assert.deepEqual(hostHints("generic", null), data.profiles.generic.hints);
    assert.deepEqual(hostHints("unraid", data), data.profiles.unraid.hints);
    assert.deepEqual(hostHints("UNRAID ", data), data.profiles.unraid.hints);
  });
});
