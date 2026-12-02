// SPDX-License-Identifier: AGPL-3.0-only
/** The docs pack (SPEC 781.6): shards built by docs-index (Python) read by the TypeScript side, with no server. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { cpSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { DocsBudget, MAX_SESSION_CALLS, REFUSED, formatOpen, formatSearch } from "../src/docs/budget.ts";
import { copyFlag } from "../src/docs/copy.ts";
import { DIM, DocsPack, httpEmbedder } from "../src/docs/pack.ts";
import { installDocs, makeDocsTools } from "../src/docs/module.ts";
import { bestWindow, ftsMatch, queryTerms, truncateKeepCode } from "../src/docs/text.ts";
import { eriPiRoot } from "./util.ts";

const FIXTURE = join(eriPiRoot(), "core", "test", "fixtures", "docs-pack");

/** The trigram embedder of docs-index/tests/conftest.py (FakeEmbedder), same text -> same vector. */
function fakeVec(text: string): Float32Array {
  const v = new Float32Array(DIM);
  const t = ` ${text.toLowerCase().replace(/\W+/g, " ")} `;
  for (let i = 0; i < t.length - 2; i++) v[parseInt(createHash("md5").update(t.slice(i, i + 3)).digest("hex").slice(0, 8), 16) % DIM] += 1;
  return v;
}
const fakeEmbed = async (q: string) => fakeVec(q);
const NAME = "fake-trigram@1";

describe("copy flag", () => {
  it("is conservative and the same as the server's", () => {
    for (const l of ["Apache-2.0", "MIT", "CC0 / Public domain", "PSF-2.0"]) assert.equal(copyFlag(l), "ok", l);
    for (const l of ["CC BY-SA 4.0", "CC BY 4.0", "IETF Trust (copy with notice)"]) assert.equal(copyFlag(l), "ask", l);
    for (const l of ["CC BY-SA 3.0", "CC BY-SA 2.5", "proprietary", "unknown", "", null, "GPL-2.0 (docs)", "something odd"]) assert.equal(copyFlag(l), "no", String(l));
  });
});

describe("text helpers", () => {
  it("query terms and the FTS query", () => {
    assert.deepEqual(queryTerms("How do I cancel a coroutine in Kotlin?"), ["cancel", "coroutine", "kotlin"]);
    assert.ok(queryTerms("ensureActive").includes("ensure"));
    assert.equal(ftsMatch(["cancel", "x1"]), '"cancel"* OR "x1"');
    assert.equal(ftsMatch(['we"ird']), '"weird"*');
  });
  it("excerpts are capped, prefer query terms, and cap code at eight lines", () => {
    const filler = "Nothing relevant here at all. ".repeat(40);
    const ex = bestWindow(`${filler}\n\nUse ensureActive() inside the loop so cancellation is cooperative.\n\n${filler}`, ["ensureactive", "cancellation"], 550);
    assert.ok(ex.length <= 550 && ex.includes("ensureActive"));
    const code = `\`\`\`\n${Array.from({ length: 30 }, (_, i) => `l${i}`).join("\n")}\n\`\`\``;
    const c = bestWindow(code, ["l1"], 550);
    assert.ok(c.split("\n").length <= 12 && c.trimEnd().endsWith("```"));
  });
  it("truncation never leaves a code fence open", () => {
    const out = truncateKeepCode(`text before\n\n\`\`\`\n${"x = 1\n".repeat(100)}\`\`\``, 120);
    assert.equal((out.match(/```/g) ?? []).length % 2, 0);
  });
});

describe("DocsPack over a pack built by the Python builder", () => {
  it("reads the shards, with vectors and the local-only one", () => {
    const p = new DocsPack(FIXTURE, fakeEmbed, NAME);
    assert.deepEqual([...p.shards.keys()].sort(), ["ours", "so-hot", "swiftui-xcode"]);
    const st = p.stats().shards;
    assert.equal(st.ours.units, 5);
    assert.equal(st.ours.dense, true);
    assert.equal(st["swiftui-xcode"].local_only, true);
    p.close();
  });

  it("keyword mode without an embedder says so and still finds the answer", async () => {
    const p = new DocsPack(FIXTURE, null, null);
    const r = await p.search("cancel coroutine ensureActive", { limit: 3 });
    assert.equal(r.mode, "keyword");
    assert.ok(r.results.slice(0, 2).some((h) => h.id === "ours:kmp/coroutines.md#1"));
    assert.ok(r.results.every((h) => h.excerpt.length <= 550));
    p.close();
  });

  it("hybrid mode: the dense leg finds what the keywords miss", async () => {
    const p = new DocsPack(FIXTURE, fakeEmbed, NAME);
    const r = await p.search("cancelling coroutines cooperatively", { limit: 3 });
    assert.equal(r.mode, "hybrid");
    assert.ok(r.results.some((h) => h.id === "ours:kmp/coroutines.md#1"));
    p.close();
  });

  it("an embedder with another name, or one that fails, falls back to keywords", async () => {
    const mismatch = new DocsPack(FIXTURE, fakeEmbed, "other-model@2");
    assert.ok(mismatch.denseOff.has("ours"));
    assert.equal((await mismatch.search("coroutine cancellation")).mode, "keyword");
    mismatch.close();
    const down = new DocsPack(FIXTURE, async () => { throw new Error("down"); }, NAME);
    const r = await down.search("timeout per request");
    assert.equal(r.mode, "keyword");
    assert.ok(r.results.length > 0);
    down.close();
    const dead = new DocsPack(FIXTURE, httpEmbedder("http://127.0.0.1:9", "bge-m3"), NAME);   // nothing listens: refused at once
    assert.equal((await dead.search("timeout per request")).mode, "keyword");
    dead.close();
  });

  it("licence, author, url and the copy flag come with every Stack Overflow result", async () => {
    const p = new DocsPack(FIXTURE, fakeEmbed, NAME);
    const r = await p.search("git worktree remove dirty", { source: "stackoverflow", limit: 2 });
    const h = r.results.find((x) => x.id === "so:101")!;
    assert.equal(h.licence, "CC BY-SA 3.0");
    assert.equal(h.copy, "no");
    assert.equal(h.author, "Bob");
    assert.equal(h.attribution, "Stack Overflow post 101 by Bob, CC BY-SA 3.0 (https://stackoverflow.com/questions/101)");
    const ok = (await p.search("cancel a coroutine immediately", { source: "so" })).results.find((x) => x.id === "so:100")!;
    assert.equal(ok.copy, "ask");
    p.close();
  });

  it("source, book and kind filters", async () => {
    const p = new DocsPack(FIXTURE, fakeEmbed, NAME);
    assert.ok((await p.search("timeout", { source: "ours" })).results.length > 0);
    assert.equal((await p.search("timeout", { source: "devdocs" })).results.length, 0);
    assert.ok((await p.search("timeout", { source: "kmp" })).results.length > 0);
    assert.equal((await p.search("timeout", { source: "no-such-book" })).results.length, 0);
    assert.ok((await p.search("docker healthcheck", { kind: "qa" })).results.every((h) => h.kind === "qa"));
    p.close();
  });

  it("open clamps the size, moves to the next section, and refuses unknown ids", () => {
    const p = new DocsPack(FIXTURE, null, null);
    const o = p.open("ours:kmp/coroutines.md#1", undefined, 10)!;
    assert.ok(o.text.length <= 505);
    assert.equal(p.open("ours:kmp/coroutines.md#1", "next")!.id, "ours:kmp/coroutines.md#2");
    assert.equal(p.open("ours:nope#1"), null);
    assert.match(p.open("so:101", "a2")!.text, /^A2 \(\+25\)/);
    p.close();
  });

  it("the hot tier is skipped when the full Stack Overflow shard is also there", () => {
    const dir = mkdtempSync(join(tmpdir(), "docs-pack-"));
    cpSync(FIXTURE, dir, { recursive: true });
    for (const e of ["sqlite", "vec", "scale", "manifest.json"]) cpSync(join(dir, `so-hot.${e}`), join(dir, `so.${e}`));
    const p = new DocsPack(dir, null, null);
    assert.ok(p.shards.has("so") && !p.shards.has("so-hot"));
    p.close();
  });
});

describe("budget, text and Sources footer", () => {
  it("4 searches, 3 opens, 60 calls per session, then the one-line refusal", () => {
    const b = new DocsBudget();
    for (let i = 0; i < 4; i++) assert.equal(b.admit("search"), null);
    assert.equal(b.admit("search"), REFUSED);
    for (let i = 0; i < 3; i++) assert.equal(b.admit("open"), null);
    assert.equal(b.admit("open"), REFUSED);
    b.newTurn();
    assert.equal(b.admit("search"), null);
    let allowed = 0;
    const s = new DocsBudget();
    for (let i = 0; i < 70; i++) { if (s.admit("search") === null) allowed++; s.newTurn(); }
    assert.equal(allowed, MAX_SESSION_CALLS);
  });

  it("the token budget stops everything", () => {
    const b = new DocsBudget();
    b.admit("search");
    b.current.tokens = 4000;
    assert.equal(b.admit("open"), REFUSED);
    assert.match(b.header(), /~0\.0k\/4k tokens left/);
  });

  it("result text is the server's text; the footer lists opened units first and is deterministic", async () => {
    const p = new DocsPack(FIXTURE, null, null);
    const t = makeDocsTools(() => p);
    const s = await t.search({ query: "cancel a coroutine immediately", source: "so", lang: "kotlin" });
    assert.ok(s.text.startsWith('<external-content source="docs"'));
    assert.match(s.text, /docs_search "cancel a coroutine immediately" -> \d results? \[mode: keyword; budget: 1\/4 searches, 0\/3 opens, ~[\d.]+k\/4k tokens left this turn\]/);
    assert.match(s.text, /id=so:100  Stack Overflow, qa, answer, accepted, \+87, 2021, CC BY-SA 4\.0, by Ann  \[copy: ask \(<=6 lines of code, say where it comes from\)\]/);
    await t.open({ id: "so:101" });
    const f = t.budget.footer().split("\n");
    assert.equal(f[0], "Sources:");
    assert.equal(f[1], "- Stack Overflow post 101 by Bob, CC BY-SA 3.0 (https://stackoverflow.com/questions/101)");
    assert.equal(t.budget.footer(), t.budget.footer());
    p.close();
  });

  it("formatSearch and formatOpen without a pack: the plain message", async () => {
    const t = makeDocsTools(() => null);
    assert.deepEqual(await t.search({ query: "x" }), { text: "no offline docs index on this machine", ok: false });
    assert.equal(formatSearch("zzz", { mode: "keyword", results: [] }, "b").includes("no match"), true);
    void formatOpen;
  });

  it("a failed open does not burn the budget", async () => {
    const p = new DocsPack(FIXTURE, null, null);
    const t = makeDocsTools(() => p);
    for (let i = 0; i < 5; i++) await t.open({ id: "nope:1" });
    assert.equal(t.budget.current.opens, 0);
    p.close();
  });
});

describe("the module", () => {
  function fakePi() {
    const tools = new Map<string, { execute: (id: string, p: Record<string, unknown>) => Promise<{ content: { text: string }[] }> }>();
    const handlers = new Map<string, (e: unknown) => unknown>();
    return { tools, handlers, pi: { registerTool: (t: { name: string }) => void tools.set(t.name, t as never), on: (n: string, h: (e: unknown) => unknown) => void handlers.set(n, h) } as never };
  }

  it("registers nothing when there is no pack (no tools, nothing in the prompt)", () => {
    const f = fakePi();
    installDocs(f.pi, { ERI_DOCS_DIR: join(tmpdir(), "no-such-docs-pack") });
    assert.equal(f.tools.size, 0);
    assert.equal(f.handlers.size, 0);
  });

  it("registers the two tools and appends the Sources footer to the final answer only", async () => {
    const f = fakePi();
    installDocs(f.pi, { ERI_DOCS_DIR: FIXTURE });
    assert.deepEqual([...f.tools.keys()], ["docs_search", "docs_open"]);
    f.handlers.get("before_agent_start")!({});
    const r = await f.tools.get("docs_search")!.execute("1", { query: "git worktree remove dirty", source: "stackoverflow" });
    assert.match(r.content[0].text, /id=so:101/);
    const mid = f.handlers.get("message_end")!({ message: { role: "assistant", content: [{ type: "text", text: "looking" }, { type: "toolCall", name: "x" }] } });
    assert.equal(mid, undefined);                                               // a message with a tool call is not the answer
    const end = f.handlers.get("message_end")!({ message: { role: "assistant", content: [{ type: "text", text: "Use --force." }] } }) as { message: { content: { text: string }[] } };
    assert.match(end.message.content[0].text, /^Use --force\.\n\nSources:\n- Stack Overflow post 100 by Ann/);
    assert.equal(f.handlers.get("message_end")!({ message: { role: "assistant", content: [{ type: "text", text: "again" }] } }), undefined);   // once
    assert.equal(f.handlers.get("message_end")!({ message: { role: "user", content: [{ type: "text", text: "hi" }] } }), undefined);
  });
});
