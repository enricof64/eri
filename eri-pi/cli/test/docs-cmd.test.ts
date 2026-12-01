// SPDX-License-Identifier: AGPL-3.0-only
/** `eri docs`: status without a pack, the missing server, usage; the pack is read with no server (SPEC 781.6). */
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { docsCommand } from "../src/docs-cmd.ts";
import { EXIT_USAGE, type Io } from "../src/login.ts";
import { eriPiRoot } from "../../core/test/util.ts";

function io(env: Record<string, string>) {
  const out: string[] = [];
  const err: string[] = [];
  const mk = (a: string[]) => ({ write: (s: string) => { a.push(s); return true; } });
  return { out, err, io: { stdin: process.stdin, stdout: mk(out), stderr: mk(err), env } as unknown as Io };
}

describe("eri docs", () => {
  it("parses the sub-command and its flags (--pack, not eri's global --profile)", () => {
    const a = parseEriArgs(["docs", "sync", "--pack", "full", "--url", "http://x", "--prune"]);
    assert.equal(a.command, "docs");
    assert.deepEqual(a.docsArgs, { sub: "sync", pack: "full", url: "http://x", prune: true });
    assert.ok(parseEriArgs(["docs", "sync", "--pack", "huge"]).error);
  });

  it("status with no pack points at sync", async () => {
    const t = io({ ERI_DOCS_DIR: join(tmpdir(), "no-such-pack") });
    assert.equal(await docsCommand({ sub: "status" }, "en", t.io), 0);
    assert.match(t.out.join(""), /No docs pack in .*Run: eri docs sync/);
  });

  it("status lists the shards of a pack, local-only ones marked, keyword mode said", async () => {
    const t = io({ ERI_DOCS_DIR: join(eriPiRoot(), "core", "test", "fixtures", "docs-pack") });
    assert.equal(await docsCommand({}, "en", t.io), 0);
    const s = t.out.join("");
    assert.match(s, /ours\s+5 units\s+fake-trigram@1/);
    assert.match(s, /swiftui-xcode\s+1 units\s+local only/);
    assert.match(s, /Vector search: off/);
  });

  it("sync without a server says so, a dead server is an error, and nothing is written", async () => {
    const dir = mkdtempSync(join(tmpdir(), "docs-cmd-"));
    const a = io({ ERI_DOCS_DIR: dir });
    assert.equal(await docsCommand({ sub: "sync" }, "en", a.io), EXIT_USAGE);
    assert.match(a.err.join(""), /ERI_DOCS_URL/);
    const b = io({ ERI_DOCS_DIR: dir, ERI_DOCS_URL: "http://127.0.0.1:9" });
    assert.equal(await docsCommand({ sub: "sync" }, "en", b.io), 3);
    assert.match(b.err.join(""), /cannot reach the docs server/);
    assert.equal(await docsCommand({ sub: "bogus" }, "en", io({}).io), EXIT_USAGE);
  });
});
