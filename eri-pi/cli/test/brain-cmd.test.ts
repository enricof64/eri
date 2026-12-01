// SPDX-License-Identifier: AGPL-3.0-only
/** `eri brain personal` and `--ticket` (SPEC §482): personal data is off by default and the switch is explicit. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { brainCommand } from "../src/brain-cmd.ts";
import type { Io } from "../src/login.ts";
import { readConfig, writeConfig } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-brain-cmd-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

function io() {
  let out = "";
  let err = "";
  const sink = (f: (s: string) => void) => ({ write: (s: string) => (f(s), true) }) as unknown as NodeJS.WriteStream;
  const x: Io = { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env: {} };
  return { x, out: () => out, err: () => err };
}

describe("eri brain personal", () => {
  it("parses the command, --yes and --ticket", () => {
    const a = parseEriArgs(["brain", "personal", "on", "--yes"]);
    assert.deepEqual([a.command, a.sub, a.value, a.yes], ["brain", "personal", "on", true]);
    assert.equal(parseEriArgs(["--ticket", "ERI-42", "-p", "x"]).ticket, "ERI-42");
    assert.deepEqual(parseEriArgs(["--ticket=ERI-42"]).ticket, "ERI-42");
    assert.ok(parseEriArgs(["--ticket", "no spaces"]).error);
    assert.ok(parseEriArgs(["--ticket", "../x"]).error);
  });

  it("is off by default, needs --yes to turn on, and turns off without it", async () => {
    const dir = mkdtempSync(join(tmp, "a-"));
    writeConfig(dir, { server: "https://eri.example.test" });
    const a = io();
    assert.equal(await brainCommand("personal", "status", false, dir, "en", a.x), 0);
    assert.match(a.out(), /off \(work context only\)/);
    assert.equal(readConfig(dir).brainPersonal, undefined);
    const b = io();
    assert.equal(await brainCommand("personal", "on", false, dir, "en", b.x), 1, "no --yes: nothing changes");
    assert.match(b.out(), /--yes/);
    assert.equal(readConfig(dir).brainPersonal, undefined);
    const c = io();
    assert.equal(await brainCommand("personal", "on", true, dir, "it", c.x), 0);
    assert.equal(readConfig(dir).brainPersonal, true);
    assert.equal(readConfig(dir).server, "https://eri.example.test", "the rest of the config is kept");
    assert.match(c.out(), /ATTIVI/);
    assert.equal((statSync(join(dir, "eri.json")).mode & 0o022), 0, "no secret here, but never group/world writable");
    const d = io();
    await brainCommand("personal", "off", false, dir, "en", d.x);
    assert.equal(readConfig(dir).brainPersonal, undefined);
  });

  it("refuses anything else", async () => {
    const dir = mkdtempSync(join(tmp, "a-"));
    for (const [s, v] of [["nope", undefined], ["personal", "maybe"]] as const) {
      const a = io();
      assert.equal(await brainCommand(s, v, false, dir, "en", a.x), 1);
      assert.match(a.err(), /usage/);
    }
  });
});
