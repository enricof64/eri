// SPDX-License-Identifier: AGPL-3.0-only
/** `eri docs sync`: resumable, verified, a no-op when current, and local-only shards stay put (SPEC 781.6). */
import assert from "node:assert/strict";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { DocsPack, SyncError, syncPack } from "../src/docs/index.ts";
import { eriPiRoot } from "./util.ts";

const FIXTURE = join(eriPiRoot(), "core", "test", "fixtures", "docs-pack");
const tmp = (): string => mkdtempSync(join(tmpdir(), "docs-sync-"));

/** A fake docs server over the fixture: /v1/pack and /v1/file with Range, like docs-index/service.py. */
function server(names: string[], opts: { corrupt?: string; token?: string } = {}) {
  const hits: { url: string; range?: string }[] = [];
  const shards = names.map((n) => {
    const m = JSON.parse(readFileSync(join(FIXTURE, `${n}.manifest.json`), "utf8"));
    const files: Record<string, unknown> = {};
    for (const e of ["sqlite", "vec", "scale"]) files[e] = { name: `${n}.${e}`, ...m.files[e] };
    return { name: n, units: m.units, manifest: m, files, bytes: m.bytes };
  });
  const fetchFn = (async (input: string | URL, init?: RequestInit) => {
    const url = String(input);
    const h = (init?.headers ?? {}) as Record<string, string>;
    hits.push({ url, range: h.range });
    if (opts.token && h.authorization !== `Bearer ${opts.token}`) return new Response("no", { status: 401 });
    if (url.includes("/v1/pack")) {
      if (!url.endsWith("profile=lite")) return new Response("no", { status: 404 });
      return new Response(JSON.stringify({ profile: "lite", shards, bytes: 0 }), { status: 200 });
    }
    const name = decodeURIComponent(url.split("/v1/file/")[1]);
    let body = readFileSync(join(FIXTURE, name));
    if (opts.corrupt === name) body = Buffer.concat([body.subarray(0, body.length - 1), Buffer.from([body[body.length - 1] ^ 1])]);
    const m = /bytes=(\d+)-/.exec(h.range ?? "");
    if (m) return new Response(body.subarray(Number(m[1])), { status: 206 });
    return new Response(body, { status: 200 });
  }) as typeof fetch;
  return { fetchFn, hits };
}

describe("docs sync", () => {
  it("downloads a profile, verifies it, and the pack then searches offline", async () => {
    const dir = tmp();
    const s = server(["ours", "so-hot"]);
    const r = await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn });
    assert.deepEqual(r.updated.sort(), ["ours", "so-hot"]);
    assert.ok(!existsSync(join(dir, "ours.sqlite.part")) && !existsSync(join(dir, "ours.sqlite.new")));
    const p = new DocsPack(dir, null, null);                         // no server any more: the pack stands alone
    assert.ok((await p.search("timeout per request")).results.length > 0);
    p.close();
  });

  it("is a no-op when everything is current (only the listing is fetched)", async () => {
    const dir = tmp();
    const s = server(["ours"]);
    await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn });
    const n = s.hits.length;
    const r = await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn });
    assert.deepEqual(r.current, ["ours"]);
    assert.equal(r.updated.length, 0);
    assert.equal(s.hits.length, n + 1);
  });

  it("resumes a partial file with a Range request", async () => {
    const dir = tmp();
    const full = readFileSync(join(FIXTURE, "ours.sqlite"));
    writeFileSync(join(dir, "ours.sqlite.new.part"), full.subarray(0, 10000));
    const s = server(["ours"]);
    const r = await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn });
    assert.deepEqual(r.updated, ["ours"]);
    assert.ok(s.hits.some((h) => h.range === "bytes=10000-"));
    assert.deepEqual(readFileSync(join(dir, "ours.sqlite")), full);
  });

  it("a corrupted download is refused and leaves nothing half-installed", async () => {
    const dir = tmp();
    const s = server(["ours"], { corrupt: "ours.vec" });
    await assert.rejects(syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn }), /does not match the listing/);
    assert.ok(!existsSync(join(dir, "ours.manifest.json")) && !existsSync(join(dir, "ours.vec.new.part")));
  });

  it("never replaces or removes a local-only shard", async () => {
    const dir = tmp();
    cpSync(FIXTURE, dir, { recursive: true });                       // has swiftui-xcode (local_only)
    const before = readFileSync(join(dir, "swiftui-xcode.sqlite"));
    const s = server(["swiftui-xcode", "ours"]);
    const r = await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: s.fetchFn, prune: true });
    assert.deepEqual(r.skipped, ["swiftui-xcode"]);                  // a server that lists it is not obeyed
    assert.deepEqual(readFileSync(join(dir, "swiftui-xcode.sqlite")), before);
    assert.ok(!s.hits.some((h) => h.url.includes("swiftui-xcode.")));
    assert.ok(!r.removed.includes("swiftui-xcode"));
    assert.ok(r.removed.includes("so-hot"));                         // pruned: not in the listing
  });

  it("says what is wrong: bad token, unknown profile, server down", async () => {
    const s = server(["ours"], { token: "good" });
    await assert.rejects(syncPack({ dir: tmp(), url: "http://docs.test", profile: "lite", token: "bad", fetchFn: s.fetchFn }), /refused the token/);
    await assert.rejects(syncPack({ dir: tmp(), url: "http://docs.test", profile: "full", token: "good", fetchFn: s.fetchFn }), /unknown profile/);
    const down = (async () => { throw new Error("ECONNREFUSED"); }) as unknown as typeof fetch;
    await assert.rejects(syncPack({ dir: tmp(), url: "http://docs.test", profile: "lite", fetchFn: down }), (e: unknown) => e instanceof SyncError && /cannot reach/.test((e as Error).message));
  });

  it("an unsafe shard name from the server is skipped", async () => {
    const dir = tmp();
    mkdirSync(dir, { recursive: true });
    const f = (async () => new Response(JSON.stringify({ profile: "lite", bytes: 0, shards: [{ name: "../evil", manifest: { source: "x", units: 1 }, files: {} }] }), { status: 200 })) as unknown as typeof fetch;
    const r = await syncPack({ dir, url: "http://docs.test", profile: "lite", fetchFn: f });
    assert.deepEqual(r.skipped, ["../evil"]);
    assert.equal(statSync(dir).isDirectory(), true);
  });
});
