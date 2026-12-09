// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { DEFAULT_CLASSIC, SHIPPED, cleanHost, forgeReadOnly, loadClassicParams, netReadOnly, paramsFromSettings, relaxedAllow } from "../src/classic.ts";
import { applyMode, type Decision } from "../src/policy.ts";
import { eriPiRoot } from "./util.ts";

interface Row {
  fn: "net_read" | "forge_read" | "clean_host";
  cmd?: string;
  known?: string[];
  value?: string;
  want: boolean | string | null;
}

describe("classic: the golden rows decided by code-runner (policy/classic_golden.jsonl)", () => {
  const rows = readFileSync(join(eriPiRoot(), "core/policy/classic_golden.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l) as Row);
  it(`decides all ${rows.length} rows as the Python implementation`, () => {
    assert.ok(rows.length > 100);
    const wrong: string[] = [];
    for (const r of rows) {
      const got = r.fn === "net_read" ? netReadOnly(r.cmd!, r.known!) : r.fn === "forge_read" ? forgeReadOnly(r.cmd!) : cleanHost(r.value);
      if (got !== r.want) wrong.push(`${r.fn} ${JSON.stringify(r.cmd ?? r.value)} ${JSON.stringify(r.known ?? "")}: want ${r.want}, got ${got}`);
    }
    assert.deepEqual(wrong, []);
  });
});

describe("classic: ask mode", () => {
  const ask = (reason: string, extra: Partial<Decision> = {}): Decision => ({ action: "ask", reason, scope: "external", ...extra });
  const on = DEFAULT_CLASSIC;
  it("lets a plain GET to a known host and a read-only forge CLI through, nothing else", () => {
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl https://pypi.org/simple/x/" }, on).action, "allow");
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl https://example.com" }, on).action, "ask");
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl -X POST https://pypi.org/x" }, on).action, "ask");
    assert.equal(applyMode(ask("forge CLI"), "ask", "bash", { command: "gh pr view 12" }, on).action, "allow");
    assert.equal(applyMode(ask("forge CLI"), "ask", "bash", { command: "gh pr merge 12" }, on).action, "ask");
    // what is not the same on a person's own machine still asks: installs, inline code, a history rewrite, a publish, a git remote
    for (const [r, c] of [["package install", "pip install x"], ["inline interpreter code", "python3 -c 1"], ["git history/destructive", "git reset --hard"],
      ["package publish", "npm publish"], ["git remote operation", "git push"]] as const) {
      assert.equal(applyMode(ask(r), "ask", "bash", { command: c }, on).action, "ask", r);
    }
  });
  it("never lifts a deny or a noAuto ask (the exfiltration guard), and does nothing without the parameter or when switched off", () => {
    const guard = ask("network tool: this session has read private data (exfiltration guard)", { noAuto: true });
    assert.equal(applyMode(guard, "ask", "bash", { command: "curl https://pypi.org/x" }, on).action, "ask");
    assert.equal(applyMode({ action: "deny", reason: "x", scope: "external" } as Decision, "ask", "bash", { command: "curl https://pypi.org" }, on).action, "deny");
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl https://pypi.org/x" }).action, "ask");
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl https://pypi.org/x" }, { ...on, relaxed: false }).action, "ask");
    assert.equal(relaxedAllow(ask("network tool"), "write", {}, on), false);
  });
  it("honours the person's extra hosts", () => {
    const p = paramsFromSettings({ relaxed: true, known_hosts_extra: ["docs.example.org", "localhost", "10.0.0.1", "A.Example.COM.", 5] });
    assert.deepEqual(p.knownHostsExtra, ["docs.example.org", "a.example.com"]);
    assert.ok(!p.knownHostsExtra.includes("localhost") && !p.knownHostsExtra.includes("10.0.0.1"));
    assert.equal(applyMode(ask("network tool"), "ask", "bash", { command: "curl https://docs.example.org/x" }, p).action, "allow");
  });
});

describe("classic: the shared file and the server's values", () => {
  it("ships the same minimum the runner does", () => {
    assert.ok(SHIPPED.hard_denies.includes("secret_scan") && SHIPPED.guard_armed_by.includes("host_read") && SHIPPED.defaults.relaxed === true);
  });
  it("reads the person's values from the server, falls back to the defaults, and ERI_CLASSIC_RELAXED=0 only ever turns it off", async () => {
    const ok = (async () => new Response(JSON.stringify({ settings: { relaxed: false, known_hosts_extra: ["docs.example.org"] } }))) as unknown as typeof fetch;
    assert.deepEqual(await loadClassicParams({ server: "https://s.example", token: "t", fetch: ok, env: {} }), { relaxed: false, knownHostsExtra: ["docs.example.org"] });
    const down = (async () => { throw new Error("offline"); }) as unknown as typeof fetch;
    assert.deepEqual(await loadClassicParams({ server: "https://s.example", token: "t", fetch: down, env: {} }), DEFAULT_CLASSIC);
    assert.equal((await loadClassicParams({ env: { ERI_CLASSIC_RELAXED: "0" } })).relaxed, false);
    assert.equal((await loadClassicParams({ env: { ERI_CLASSIC_RELAXED: "1" } })).relaxed, true);
  });
});
