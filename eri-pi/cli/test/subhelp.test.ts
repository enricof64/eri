// SPDX-License-Identifier: AGPL-3.0-only
/** `eri <command> --help`: every sub-command prints its usage on stdout and exits 0 (it used to say «Unknown option: --help»). */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { run } from "../src/run.ts";
import { subcommandHelp } from "../src/subhelp.ts";
import { useProfile } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-subhelp-"));
after(() => {
  useProfile(null);
  rmSync(tmp, { recursive: true, force: true });
});

function io(env: NodeJS.ProcessEnv = {}) {
  let out = "";
  let err = "";
  const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true), isTTY: false }) as unknown as NodeJS.WriteStream;
  const x = { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, envToken: null as string | null } as Io & { envToken: string | null };
  return { x, out: () => out, err: () => err };
}

const COMMANDS = ["ask", "task", "note", "agenda", "profile", "completion", "brain", "sync", "remote", "doctor", "login", "logout", "update", "about"];

describe("eri <command> --help", () => {
  for (const c of COMMANDS) {
    for (const flag of ["--help", "-h"]) {
      it(`${c} ${flag} prints the usage, exit 0, nothing on stderr`, async () => {
        for (const lang of ["it", "en"]) {
          const t = io({ PI_CODING_AGENT_DIR: tmp, ERI_LANG: lang, LANG: lang === "it" ? "it_IT.UTF-8" : "en_US.UTF-8" });
          const code = await run([c, flag], { ...t.x, piMain: (async () => { throw new Error("must not start Pi"); }) as never });
          assert.equal(code, 0, `${c} ${flag} (${lang})`);
          assert.match(t.out(), /^(uso|usage): eri /m);
          assert.equal(t.err(), "");
        }
      });
    }
  }

  it("the help flag is not an error for the parser, and the default run keeps Pi's own --help", () => {
    assert.equal(parseEriArgs(["ask", "--help"]).help, true);
    assert.equal(parseEriArgs(["ask", "--help"]).error, undefined);
    assert.equal(parseEriArgs(["--help"]).help, undefined);
  });

  it("every command of the table has text in both languages, and an unknown command has none", () => {
    for (const c of COMMANDS) {
      assert.ok(subcommandHelp(c, "it"), c);
      assert.ok(subcommandHelp(c, "en"), c);
    }
    assert.equal(subcommandHelp("run", "en"), null);
  });
});
