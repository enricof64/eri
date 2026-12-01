// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Non-regression for the command registry (SPEC §791): the surface of the CLI (what the parser makes of an argv, the
 * help of every command, `eri --help`, the three completion scripts) must not change when commands move from the central
 * tables to the registry. The snapshots were taken BEFORE the migration, from the old tables.
 */
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { completionScript } from "../src/completion.ts";
import { run } from "../src/run.ts";
import { subcommandHelp } from "../src/subhelp.ts";
import { matchSnapshot } from "../../core/test/util.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-surface-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

const NAMES = ["ask", "task", "note", "agenda", "profile", "completion", "brain", "sync", "remote", "acp", "doctor", "login", "logout", "update", "model", "key", "about", "run", "version", "nope"];

const CORPUS: string[][] = [
  [],
  ["-v"],
  ["--version", "--verbose"],
  ["--color", "256", "--lang", "en", "--no-anim", "--access", "plan", "--profile", "work", "--ticket", "T-1", "--space", "s1", "-p", "hi"],
  ["--color", "pink"],
  ["--access=bypass", "--lang=it"],
  ["--", "--version"],
  ["about", "--license"],
  ["about", "--x"],
  ["login", "https://x.example", "--provider", "g", "--no-verify"],
  ["login", "--local", "--base-url", "http://h:1/v1", "--model", "m"],
  ["login", "--pair", "CODE", "--token-stdin", "--no-provider"],
  ["logout", "x"],
  ["update", "--check"],
  ["update", "--nope"],
  ["doctor"],
  ["doctor", "x"],
  ["sync", "status", "--here"],
  ["sync", "enable", "--ci"],
  ["remote", "pair", "CODE"],
  ["remote", "enable", "--yes"],
  ["ask", "q", "words", "--json", "--personal", "--space", "s", "-y"],
  ["task", "add", "t", "--due", "2026-01-01"],
  ["task", "list", "--when", "week", "--all"],
  ["task", "list", "--when", "never"],
  ["note", "add", "x", "--title", "T"],
  ["agenda", "week", "--json"],
  ["profile", "add", "n", "--server", "https://s", "--space", "a", "--model", "m"],
  ["profile", "set-trailers", "A: b", "C: d"],
  ["profile", "rm", "n", "--yes"],
  ["brain", "personal", "on", "--yes"],
  ["completion", "bash"],
  ["completion", "--x"],
  ["acp", "--access", "ask", "--profile", "p"],
  ["model"],
  ["model", "use", "local"],
  ["model", "add-endpoint", "e", "--base-url", "http://x", "--model", "m", "--key-env", "K", "--context", "8192", "--price-in", "1", "--price-out", "2", "--no-tools"],
  ["model", "doctor", "--no-tools"],
  ["model", "--bad"],
  ["key", "set", "openrouter", "--stdin"],
  ["key", "rm", "anthropic", "extra"],
  ["key", "--bad"],
  ["install", "foo"],
  ["-c", "--model", "x"],
  ["login", "--help"],
  ["model", "-h"],
];

function io() {
  let out = "";
  let err = "";
  const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true), isTTY: false }) as unknown as NodeJS.WriteStream;
  return { x: { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env: { PI_CODING_AGENT_DIR: tmp, ERI_LANG: "en", LANG: "en_US.UTF-8" } as NodeJS.ProcessEnv, envToken: null as string | null }, out: () => out, err: () => err };
}

describe("the CLI surface does not change (registry migration)", () => {
  it("what the parser makes of each argv", () => {
    matchSnapshot("cli", "surface-parse", CORPUS.map((a) => `${JSON.stringify(a)}\n${JSON.stringify(parseEriArgs(a), null, 1)}`).join("\n\n") + "\n");
  });
  it("the usage of every command, in both languages", () => {
    const parts: string[] = [];
    for (const lang of ["it", "en"] as const) for (const n of NAMES) parts.push(`## ${lang} ${n}\n${subcommandHelp(n, lang) ?? "(none)"}`);
    matchSnapshot("cli", "surface-subhelp", `${parts.join("\n\n")}\n`);
  });
  it("eri --help, and `eri COMMAND --help` for each command", async () => {
    const parts: string[] = [];
    for (const argv of [["--help"], ...NAMES.filter((n) => !["run", "version", "nope"].includes(n)).map((n) => [n, "--help"])]) {
      const t = io();
      const code = await run(argv, { ...t.x, piMain: (async () => {}) as never });
      parts.push(`## ${argv.join(" ")} (exit ${code})\n${t.out()}\n--stderr--\n${t.err()}`);
    }
    matchSnapshot("cli", "surface-help", parts.join("\n\n"));
  });
  it("the completion scripts", () => {
    for (const shell of ["bash", "zsh", "fish"]) matchSnapshot("cli", `surface-completion-${shell}`, completionScript(shell)!);
  });
});
