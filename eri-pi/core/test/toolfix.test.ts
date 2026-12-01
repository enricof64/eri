// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { extract, fixMessage, installToolfix, type ToolSchemas } from "../src/toolfix.ts";
import { eriPiRoot } from "./util.ts";

interface Vec {
  name: string;
  text: string;
  tools: Record<string, Record<string, string>>;
  clean: string;
  calls: Array<{ name: string; args: Record<string, unknown> }>;
  names: string[];
}
const schemas = (t: Vec["tools"]): ToolSchemas => new Map(Object.entries(t).map(([n, p]) => [n, Object.fromEntries(Object.entries(p).map(([k, type]) => [k, { type }]))]));

describe("toolfix: golden vectors shared with brain-assist/assist/toolcall_text.py", () => {
  const vectors = readFileSync(join(eriPiRoot(), "core/policy/toolcall_golden.jsonl"), "utf8")
    .split("\n")
    .filter(Boolean)
    .map((l) => JSON.parse(l) as Vec);
  assert.ok(vectors.length >= 9);
  for (const v of vectors) {
    it(v.name, () => {
      const x = extract(v.text, schemas(v.tools));
      assert.equal(x.clean, v.clean);
      assert.deepEqual(x.calls, v.calls);
      assert.deepEqual(x.names, v.names);
    });
  }
});

describe("toolfix: the message rewrite", () => {
  const tools: ToolSchemas = new Map([["bash", { command: { type: "string" } }]]);
  const call = "<tool_call><function=bash><parameter=command>ls</parameter></function></tool_call>";
  it("a text call becomes a toolCall block, the prose stays, ids are fresh", () => {
    const r = fixMessage([{ type: "thinking", text: "t" }, { type: "text", text: `Running it. ${call}` }], tools, () => "id1")!;
    assert.equal(r.converted, 1);
    assert.deepEqual(r.content.map((b) => b.type), ["thinking", "text", "toolCall"]);
    assert.equal(r.content[1].text, "Running it.");
    assert.deepEqual(r.content[2], { type: "toolCall", id: "id1", name: "bash", arguments: { command: "ls" } });
  });
  it("nothing to do without markup; with a structured call already present the markup is only stripped", () => {
    assert.equal(fixMessage([{ type: "text", text: "plain" }], tools), undefined);
    const r = fixMessage([{ type: "text", text: call }, { type: "toolCall", id: "x", name: "bash", arguments: { command: "ls" } }], tools)!;
    assert.equal(r.converted, 0);
    assert.equal(r.content.filter((b) => b.type === "toolCall").length, 1);
  });
  it("unknown tool or cut call: not run, said so; no tools known (length stop): nothing converted", () => {
    const u = fixMessage([{ type: "text", text: "<tool_call><function=rm><parameter=path>/</parameter></function></tool_call>" }], tools)!;
    assert.equal(u.converted, 0);
    assert.match(u.content.at(-1)!.text!, /not run/);
    const c = fixMessage([{ type: "text", text: "<tool_call><function=bash><parameter=command>rm -r" }], tools)!;
    assert.equal(c.converted, 0);
    assert.match(c.content.at(-1)!.text!, /not run/);
    assert.equal(fixMessage([{ type: "text", text: call }], new Map())!.converted, 0);
  });
  it("the extension: rewrites assistant messages, stopReason toolUse, leaves other roles", async () => {
    let h: any;
    const pi: any = { on: (_n: string, f: any) => (h = f), getActiveTools: () => ["bash"], getAllTools: () => [{ name: "bash", parameters: { properties: { command: { type: "string" } } } }] };
    installToolfix(pi);
    const r = await h({ message: { role: "assistant", stopReason: "stop", content: [{ type: "text", text: call }] } });
    assert.equal(r.message.stopReason, "toolUse");
    assert.equal(r.message.content[0].name, "bash");
    assert.equal(await h({ message: { role: "user", content: [{ type: "text", text: call }] } }), undefined);
    const cutOff = await h({ message: { role: "assistant", stopReason: "length", content: [{ type: "text", text: call }] } });
    assert.equal(cutOff.message.stopReason, "length");
    assert.ok(!cutOff.message.content.some((b: any) => b.type === "toolCall"));
  });
});
