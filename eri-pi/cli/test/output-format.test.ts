// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { applyOutputFormat, captureStdout, ResultCollector } from "../src/output-format.ts";
import { run } from "../src/run.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-outfmt-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

const ev = (o: unknown) => `${JSON.stringify(o)}\n`;
const answer = (text: string, extra: Record<string, unknown> = {}) => ev({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text }], usage: { input: 10, output: 5, cost: { total: 0.002 } }, ...extra } });

describe("--output-format", () => {
  it("the parser: three words, only for a run, anything else is an unknown argument", () => {
    assert.equal(parseEriArgs(["-p", "hi", "--output-format", "json"]).outputFormat, "json");
    assert.equal(parseEriArgs(["--output-format=stream-json", "-p", "x"]).outputFormat, "stream-json");
    assert.equal(parseEriArgs(["--output-format", "xml"]).error, "--output-format text|json|stream-json");
    assert.ok(parseEriArgs(["login", "--output-format", "json"]).error);
    assert.deepEqual(parseEriArgs(["-p", "hi", "--output-format", "json"]).piArgs, ["-p", "hi"]);
  });
  it("Pi gets JSON mode for json and stream-json, nothing for text; a mode the person chose stays", () => {
    assert.deepEqual(applyOutputFormat(["-p", "hi"], "text"), ["-p", "hi"]);
    assert.deepEqual(applyOutputFormat(["-p", "hi"], "json"), ["--mode", "json", "-p", "hi"]);
    assert.deepEqual(applyOutputFormat(["hi"], "stream-json"), ["-p", "--mode", "json", "hi"]);
    assert.deepEqual(applyOutputFormat(["-p", "--mode", "rpc", "x"], "json"), ["-p", "--mode", "rpc", "x"]);
  });
  it("the collector folds events into one result: last answer, turns, usage; an error or a non-zero exit is_error", () => {
    const c = new ResultCollector();
    const s = answer("first") + ev({ type: "tool_execution_start" }) + answer("final answer");
    c.push(s.slice(0, 40));
    c.push(s.slice(40));
    const r = c.result(0);
    assert.equal(r.result, "final answer");
    assert.equal(r.num_turns, 2);
    assert.deepEqual(r.usage, { input_tokens: 20, output_tokens: 10, cost_usd: 0.004 });
    assert.equal(r.is_error, false);
    assert.equal(r.subtype, "success");
    const e = new ResultCollector();
    e.push(answer("boom", { stopReason: "error" }));
    assert.equal(e.result(0).is_error, true);
    assert.equal(new ResultCollector().result(3).subtype, "error");
  });
  it("captureStdout hands the writes over and restores the stream, also on a throw", async () => {
    const got: string[] = [];
    const out = { write: (s: string) => (got.push(`real:${s}`), true) } as unknown as NodeJS.WriteStream;
    const real = out.write;
    await assert.rejects(captureStdout(out, (s) => got.push(`cap:${s}`), async () => {
      out.write("a");
      throw new Error("x");
    }));
    assert.deepEqual(got, ["cap:a"]);
    assert.equal(out.write, real);
  });
  it("end to end: eri -p … --output-format json prints ONE result object and nothing else", async () => {
    let out = "";
    const stdout = { write: (s: string) => ((out += s), true), isTTY: false } as unknown as NodeJS.WriteStream;
    const stderr = { write: () => true, isTTY: false } as unknown as NodeJS.WriteStream;
    const seen: string[][] = [];
    const piMain = (async (args: string[]) => {
      seen.push(args);
      process.stdout.write(answer("hello"));
    }) as never;
    const code = await run(["-p", "hi", "--output-format", "json"], { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout, stderr, env: { PI_CODING_AGENT_DIR: tmp, ERI_OFFLINE: "1", ERI_NO_ADVISOR: "1", ERI_STDIN_WAIT_MS: "50" }, envToken: null, piMain });
    assert.equal(code, 0);
    const lines = out.trim().split("\n");
    assert.equal(lines.length, 1, out);
    const r = JSON.parse(lines[0]);
    assert.equal(r.type, "result");
    assert.equal(r.result, "hello");
    assert.ok(seen[0].includes("--mode") && seen[0].includes("json"));
  });
});
