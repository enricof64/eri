// SPDX-License-Identifier: AGPL-3.0-only
/** `eri completion` (SPEC §485): the scripts, and a table that cannot drift from the argument parser. */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { globalFlags, SHELLS, completionScript } from "../src/completion.ts";
import { commands } from "../src/registry.ts";
import { run } from "../src/run.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-completion-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

describe("the table matches the parser", () => {
  it("every command is one the parser knows, with its sub-commands and flags", () => {
    for (const c of commands()) {
      assert.equal(parseEriArgs([c.name]).command, c.name, c.name);
      for (const f of c.flags ?? []) {
        const v = Array.isArray(f.value) ? [f.value[0]] : f.value ? ["x1"] : [];
        const argv = [c.name, ...(c.subs ? [c.subs[0]] : []), f.name, ...v];
        // `--version`-like words are not here: only flags the command itself accepts
        assert.equal(parseEriArgs(argv).error, undefined, argv.join(" "));
      }
      for (const sub of c.subs ?? []) assert.equal(parseEriArgs([c.name, sub]).error, undefined, `${c.name} ${sub}`);
    }
  });

  it("every global flag is accepted before a command-less run", () => {
    for (const f of globalFlags()) {
      if (f.name === "--help" || f.name === "--version") continue;
      const v = Array.isArray(f.value) ? [f.value[0]] : f.value ? ["x1"] : [];
      assert.equal(parseEriArgs([f.name, ...v]).error, undefined, f.name);
    }
  });

  it("the help text of eri lists every command of the table", async () => {
    let out = "";
    const sink = { write: (s: string) => ((out += s), true) } as unknown as NodeJS.WriteStream;
    const stdin = new PassThrough() as unknown as NodeJS.ReadStream;
    await run(["--help"], { stdin, stdout: sink, stderr: sink, env: { PI_CODING_AGENT_DIR: tmp }, envToken: null, piMain: (async () => {}) as never });
    for (const c of commands()) assert.match(out, new RegExp(`eri ${c.name}\\b`), c.name);
  });
});

describe("the scripts", () => {
  it("name every command, sub-command and flag, and nothing of the engine's", () => {
    for (const shell of SHELLS) {
      const s = completionScript(shell)!;
      for (const c of commands()) {
        assert.ok(s.includes(c.name), `${shell}: ${c.name}`);
        for (const x of [...(c.subs ?? []), ...(c.flags ?? []).map((f) => f.name.replace(/^--/, shell === "fish" ? "" : "--"))]) assert.ok(s.includes(x), `${shell}: ${c.name} ${x}`);
      }
      assert.ok(!/--print|--continue|--resume|--thinking|--no-session/.test(s), `${shell}: Pi's flags are not eri's`);
    }
    assert.equal(completionScript("powershell"), null);
  });

  it("bash: the script parses, and completes commands, sub-commands, flags and values", () => {
    const file = join(tmp, "eri.bash");
    writeFileSync(file, completionScript("bash")!);
    execFileSync("bash", ["-n", file]);
    const complete = (line: string) => {
      const words = line.split(" ");
      const cur = words[words.length - 1];
      const script = `source ${file}; COMP_WORDS=(${words.map((w) => `'${w}'`).join(" ")}); COMP_CWORD=${words.length - 1}; _eri; printf '%s\\n' "\${COMPREPLY[@]}"`;
      return execFileSync("bash", ["-c", script], { encoding: "utf8" }).split("\n").filter(Boolean).filter((x) => x.startsWith(cur));
    };
    assert.deepEqual(complete("eri pro"), ["profile"]);
    assert.ok(complete("eri ").includes("completion") && complete("eri ").includes("--profile"));
    assert.deepEqual(complete("eri sync pa"), ["pause"]);
    assert.deepEqual(complete("eri task --wh"), ["--when"]);
    assert.deepEqual(complete("eri task list --when o"), ["overdue"]);
    assert.deepEqual(complete("eri --color 2"), ["256"]);
    assert.deepEqual(complete("eri brain personal o"), ["on", "off"]);
    assert.deepEqual(complete("eri profile add --se"), ["--server"]);
    assert.deepEqual(complete("eri notacommand --"), [], "a prompt is not completed");
    assert.deepEqual(complete("eri profile add --server ht"), [], "a free value is left alone");
  });

  it("zsh and fish: the structure is there (their parsers are not run here)", () => {
    const z = completionScript("zsh")!;
    assert.match(z, /^#compdef eri\n/);
    assert.match(z, /compdef _eri eri/);
    const f = completionScript("fish")!;
    assert.match(f, /complete -c eri -n '__fish_use_subcommand' -a 'sync'/);
    assert.match(f, /complete -c eri -n '__fish_seen_subcommand_from task' -l when -xa 'today overdue week'/);
  });

  it("`eri completion SHELL` prints the script, an unknown shell is a usage error", async () => {
    let out = "";
    let err = "";
    const mk = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true) }) as unknown as NodeJS.WriteStream;
    const io = { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: mk((s) => (out += s)), stderr: mk((s) => (err += s)), env: { PI_CODING_AGENT_DIR: tmp }, envToken: null };
    assert.equal(await run(["completion", "bash"], io), 0);
    assert.equal(out, completionScript("bash"));
    assert.equal(await run(["completion", "tcsh"], io), 1);
    assert.match(err, /bash\|zsh\|fish/);
  });
});
