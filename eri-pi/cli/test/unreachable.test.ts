// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The server is behind a VPN: when it cannot be reached, `eri` says so
 * (VPN), and a run with nothing saved to fall back on stops there instead of
 * leaving the person with Pi's «No API key found» or «Connection error».
 */
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { describe, it } from "node:test";
import { run } from "../src/run.ts";

const down = (async () => {
  throw Object.assign(new TypeError("fetch failed"), { cause: { code: "EHOSTUNREACH" } });
}) as typeof fetch;

async function eriRun(config: Record<string, unknown>, args: string[], tty = false) {
  const dir = mkdtempSync(join(tmpdir(), "eri-vpn-"));
  writeFileSync(join(dir, "eri.json"), JSON.stringify({ server: "https://assist.example.test", baseUrl: "https://assist.example.test/v1/code/llm/v1", ...config }));
  writeFileSync(join(dir, "eri-credentials.json"), JSON.stringify({ token: "sbmcp_test_device_token_0123456789" })); // gitleaks:allow (a fake token for the test)
  chmodSync(join(dir, "eri-credentials.json"), 0o600);
  let err = "";
  let started = false;
  const sink = { write: () => true } as unknown as NodeJS.WriteStream;
  const stdin = Object.assign(new PassThrough(), { isTTY: tty }) as unknown as NodeJS.ReadStream;
  const errSink = { write: (s: string) => ((err += s), true), isTTY: tty } as unknown as NodeJS.WriteStream;
  const code = await run(args, {
    stdin,
    stdout: Object.assign(sink, { isTTY: tty }),
    stderr: errSink,
    env: { PI_CODING_AGENT_DIR: dir, ERI_LANG: "en" },
    envToken: null,
    fetch: down,
    piMain: (async () => {
      started = true;
    }) as never,
  });
  return { code, err, started };
}

describe("an unreachable ERI server", () => {
  it("names the VPN and still starts when a model was saved", async () => {
    const r = await eriRun({ model: "eri-high" }, ["-p", "hi"]);
    assert.match(r.err, /VPN/);
    assert.ok(r.started);
  });

  it("stops a headless run with nothing saved, naming the VPN", async () => {
    const r = await eriRun({}, ["-p", "hi"]);
    assert.equal(r.code, 4);
    assert.match(r.err, /VPN/);
    assert.ok(!r.started);
  });

  it("lets a headless run with an explicit local model go on", async () => {
    const r = await eriRun({}, ["-p", "hi", "--provider", "local", "--model", "m"]);
    assert.ok(r.started);
  });

  it("in a terminal it warns and starts (the person can /login or pick a model)", async () => {
    const r = await eriRun({}, [], true);
    assert.match(r.err, /VPN/);
    assert.ok(r.started);
  });
});
