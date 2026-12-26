// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { noticeOff, updateEnv, updateNotice, UPDATE_CHECK_FILE } from "../src/update-notice.ts";

const SHA = "a".repeat(64);
const body = (v: string) => ({ version: v, tarball: `eri-${v}.tgz`, sha256: SHA });
const mk = (calls: string[], v: string, ok = true): typeof fetch =>
  (async (u: unknown) => {
    calls.push(String(u));
    if (!ok) throw new Error("down");
    return { ok: true, json: async () => body(v) } as Response;
  }) as typeof fetch;
const base = () => ({ lang: "en" as const, current: "0.3.3", dir: mkdtempSync(join(tmpdir(), "eri-un-")), server: "https://srv.example/", env: {} as NodeJS.ProcessEnv });

describe("update notice", () => {
  it("says a newer version exists, from {server}/app/eri/latest.json, and caches for 24 h", async () => {
    const calls: string[] = [];
    const o = { ...base(), now: () => 1_000_000 };
    assert.equal(await updateNotice({ ...o, fetch: mk(calls, "0.4.0") }), "eri 0.4.0 is available (you have 0.3.3): run `eri update`.");
    assert.deepEqual(calls, ["https://srv.example/app/eri/latest.json"]);
    assert.ok(await updateNotice({ ...o, now: () => 1_000_000 + 3600_000, fetch: mk(calls, "9.9.9") })); // from the cache: no 2nd request
    assert.equal(calls.length, 1);
    await updateNotice({ ...o, now: () => 1_000_000 + 25 * 3600_000, fetch: mk(calls, "0.4.0") });
    assert.equal(calls.length, 2);
  });
  it("silent when up to date, unreachable, without a source; ERI_UPDATE_URL wins", async () => {
    const calls: string[] = [];
    assert.equal(await updateNotice({ ...base(), fetch: mk(calls, "0.3.3") }), null);
    assert.equal(await updateNotice({ ...base(), fetch: mk(calls, "x", false) }), null);
    assert.equal(await updateNotice({ ...base(), server: undefined, fetch: mk(calls, "0.4.0") }), null);
    const o = base();
    await updateNotice({ ...o, env: { ERI_UPDATE_URL: "https://x.example/l.json" }, fetch: mk(calls, "0.4.0") });
    assert.equal(calls.at(-1), "https://x.example/l.json");
  });
  it("an unreachable server is asked once a day (the old answer is kept), a corrupt cache is ignored", async () => {
    const calls: string[] = [];
    const o = { ...base(), now: () => 5_000_000 };
    await updateNotice({ ...o, fetch: mk(calls, "0.4.0") });
    await updateNotice({ ...o, now: () => 5_000_000 + 25 * 3600_000, fetch: mk(calls, "x", false) });
    assert.equal(JSON.parse(readFileSync(join(o.dir, UPDATE_CHECK_FILE), "utf8")).latest.version, "0.4.0");
    writeFileSync(join(o.dir, UPDATE_CHECK_FILE), "{ nope");
    assert.ok(await updateNotice({ ...o, fetch: mk(calls, "0.4.0") }));
  });
  it("off in -p/pipes, child agents, CI, --offline and with ERI_NO_UPDATE_CHECK", () => {
    assert.equal(noticeOff({}, false, []), false);
    assert.equal(noticeOff({}, true, []), true);
    assert.equal(noticeOff({ ERI_NO_UPDATE_CHECK: "1" }, false, []), true);
    assert.equal(noticeOff({ ERI_SUBAGENT_DEPTH: "1" }, false, []), true);
    assert.equal(noticeOff({ PI_OFFLINE: "1" }, false, []), true);
    assert.equal(noticeOff({}, false, ["--offline"]), true);
  });
});

describe("where a profile without a server looks for latest.json", () => {
  it("uses the profile's updateUrl (https only), else the server of an eri login base URL, else nothing", () => {
    assert.equal(updateEnv({}, { updateUrl: "https://x.example/app/eri/latest.json" }).ERI_UPDATE_URL, "https://x.example/app/eri/latest.json");
    assert.equal(updateEnv({}, { updateUrl: "http://x.example/l.json" }).ERI_UPDATE_URL, undefined);
    assert.equal(updateEnv({}, { baseUrl: "https://srv.example/v1/code/llm/v1" }).ERI_UPDATE_URL, "https://srv.example/app/eri/latest.json");
    assert.equal(updateEnv({}, { baseUrl: "http://172.22.0.34:8080/v1" }).ERI_UPDATE_URL, undefined);
    assert.equal(updateEnv({}, { baseUrl: "http://192.168.1.5:8080/v1/code/llm/v1" }).ERI_UPDATE_URL, undefined);
    assert.equal(updateEnv({}, { baseUrl: "http://127.0.0.1:8080/v1/code/llm/v1" }).ERI_UPDATE_URL, "http://127.0.0.1:8080/app/eri/latest.json");
    assert.equal(updateEnv({ ERI_UPDATE_URL: "https://env.example/l.json" }, { updateUrl: "https://x.example/l.json" }).ERI_UPDATE_URL, "https://env.example/l.json");
  });
});
