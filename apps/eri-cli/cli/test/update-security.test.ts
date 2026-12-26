// SPDX-License-Identifier: MPL-2.0
// V7: `eri update` checks WHO made the release (Ed25519), caps the download, never goes back to an older version.
import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { describe, it } from "node:test";
import { MAX_UPDATE_BYTES, PINNED_UPDATE_KEYS, parseLatest, update, updateKeys, updateMessage, verifyUpdateSignature } from "../src/update.ts";

const tgz = Buffer.from("fake tarball");
const sha = createHash("sha256").update(tgz).digest("hex");
const mk = () => {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const pem = publicKey.export({ type: "spki", format: "pem" }).toString();
  const raw = publicKey.export({ type: "spki", format: "der" }).subarray(-32).toString("base64");
  const signLatest = (l: { version: string; tarball: string; sha256: string }) => sign(null, Buffer.from(updateMessage(l)), privateKey).toString("base64");
  return { pem, raw, signLatest };
};
const rel = { version: "0.9.0", tarball: "enricof64-eri-0.9.0.tgz", sha256: sha };
const signer = mk();
const okEnv = { ERI_UPDATE_PUBKEY: signer.pem };
const signedRel = { ...rel, sig: signer.signLatest(rel) };
const serve = (latest: unknown, body: Buffer = tgz, headers: Record<string, string> = {}) =>
  (async (url: string | URL) => {
    const u = String(url);
    if (u.endsWith("/latest.json")) return Response.json(latest);
    if (u.endsWith(".tgz")) return new Response(body, { headers });
    return new Response("", { status: 404 });
  }) as typeof fetch;
async function go(latest: unknown, env: NodeJS.ProcessEnv, opts: { body?: Buffer; headers?: Record<string, string>; current?: string } = {}) {
  const lines: string[] = [];
  const installed: string[] = [];
  const code = await update({ lang: "en", current: opts.current ?? "0.1.0", server: "https://a.example.test", env, check: false, fetch: serve(latest, opts.body, opts.headers) }, (s) => lines.push(s), (s) => lines.push(`ERR ${s}`), (f) => (installed.push(f), 0));
  return { code, lines, installed };
}

describe("eri update: signature", () => {
  it("a valid signature (PEM or raw base64 key) installs; no warning about unsigned", async () => {
    const k = mk();
    const latest = { ...rel, sig: k.signLatest(rel) };
    for (const key of [k.pem, k.raw]) {
      const r = await go(latest, { ERI_UPDATE_PUBKEY: key });
      assert.equal(r.code, 0, r.lines.join("|"));
      assert.equal(r.installed.length, 1);
      assert.ok(!r.lines.some((l) => /unsigned/i.test(l)));
    }
  });
  it("with a key configured a missing, forged, wrong-key or re-targeted signature is refused (fail closed)", async () => {
    const k = mk();
    const other = mk();
    const good = k.signLatest(rel);
    const cases: Array<[string, unknown]> = [
      ["missing", { ...rel }],
      ["other key", { ...rel, sig: other.signLatest(rel) }],
      ["garbage", { ...rel, sig: "A".repeat(86) }],
      // a validly signed OLD release replayed with a new version number / another tarball hash
      ["version swapped", { ...rel, version: "9.9.9", sig: good }],
      ["hash swapped", { ...rel, sha256: createHash("sha256").update("evil").digest("hex"), sig: good }],
      ["tarball swapped", { ...rel, tarball: "evil.tgz", sig: good }],
    ];
    for (const [name, latest] of cases) {
      const r = await go(latest, { ERI_UPDATE_PUBKEY: k.pem });
      assert.equal(r.code, 1, name);
      assert.equal(r.installed.length, 0, name);
      assert.match(r.lines.join("|"), /signature/, name);
    }
  });
  it("an unparseable key never verifies; several keys: any one may match", () => {
    const k = mk();
    const latest = { ...rel, sig: k.signLatest(rel) };
    assert.equal(verifyUpdateSignature(latest, ["not a key", "AAAA"]), false);
    assert.equal(verifyUpdateSignature(latest, ["not a key", k.raw]), true);
    assert.deepEqual(updateKeys({ ERI_UPDATE_PUBKEY: " a ; b ;" }).slice(-2), ["a", "b"]);
  });
  it("the release key is pinned in the code, and a release signed by anyone else is refused with no env key", async () => {
    assert.ok(PINNED_UPDATE_KEYS.length >= 1);
    const stranger = mk();
    for (const [name, latest] of [["unsigned", rel], ["stranger", { ...rel, sig: stranger.signLatest(rel) }]] as const) {
      const r = await go(latest, {});
      assert.equal(r.code, 1, name);
      assert.equal(r.installed.length, 0, name);
      assert.match(r.lines.join("|"), /signature/, name);
    }
  });
  it("an unsigned release is refused even when the env key is empty or junk", async () => {
    for (const env of [{ ERI_UPDATE_PUBKEY: "" }, { ERI_UPDATE_PUBKEY: "junk" }]) {
      const r = await go(rel, env);
      assert.equal(r.code, 1);
      assert.equal(r.installed.length, 0);
    }
  });
  it("--check with a key and a bad signature reports failure instead of advertising the release", async () => {
    const k = mk();
    const lines: string[] = [];
    const code = await update({ lang: "en", current: "0.1.0", server: "https://a.example.test", env: { ERI_UPDATE_PUBKEY: k.pem }, check: true, fetch: serve({ ...rel }) }, (s) => lines.push(s), (s) => lines.push(`ERR ${s}`));
    assert.equal(code, 1);
  });
  it("parseLatest keeps only a well-formed signature", () => {
    assert.equal(parseLatest({ ...rel, sig: "x" })?.sig, undefined);
    assert.ok(parseLatest({ ...rel, sig: "A".repeat(86) })?.sig);
  });
});

describe("eri update: downgrade and size", () => {
  it("never installs the same or an older version, whatever the server says", async () => {
    for (const v of ["0.1.0", "0.0.9", "0.1.0-rc.1"]) {
      const old = { ...rel, version: v, tarball: `x-${v}.tgz` };
      const r = await go({ ...old, sig: signer.signLatest(old) }, okEnv, { current: "0.1.0" });
      assert.equal(r.installed.length, 0, v);
    }
  });
  it("a package bigger than the cap is refused, declared or not", async () => {
    const declared = await go(signedRel, okEnv, { headers: { "content-length": String(MAX_UPDATE_BYTES + 1) } });
    assert.equal(declared.installed.length, 0);
    assert.match(declared.lines.join("|"), /bigger than/);
    const chunk = Buffer.alloc(1024 * 1024, 1);
    const stream = new ReadableStream({
      start(c) {
        for (let i = 0; i < 201; i++) c.enqueue(chunk);
        c.close();
      },
    });
    const f = (async (url: string | URL) => (String(url).endsWith(".json") ? Response.json(signedRel) : new Response(stream))) as typeof fetch;
    const lines: string[] = [];
    const installed: string[] = [];
    const code = await update({ lang: "en", current: "0.1.0", server: "https://a.example.test", env: okEnv, check: false, fetch: f }, (s) => lines.push(s), (s) => lines.push(`ERR ${s}`), (x) => (installed.push(x), 0));
    assert.equal(code, 1);
    assert.equal(installed.length, 0);
  });
});

describe("eri update: transport", () => {
  it("refuses a plain-http update source unless it is loopback", async () => {
    for (const bad of ["http://192.168.1.5/app/eri/latest.json", "http://srv.example/latest.json", "ftp://x/latest.json"]) {
      const r = await go({ ...rel }, { ERI_UPDATE_URL: bad });
      assert.equal(r.code, 1, bad);
      assert.equal(r.installed.length, 0);
      assert.ok(r.lines.some((l) => /https is required/.test(l)), r.lines.join("|"));
    }
    const ok = await go(signedRel, { ...okEnv, ERI_UPDATE_URL: "http://127.0.0.1:8080/latest.json" });
    assert.equal(ok.code, 0, ok.lines.join("|"));
  });
});
