// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri -p "prompt"` with an open pipe that never sends anything (a CI step, a
 * parent that keeps the pipe open): Pi reads a piped stdin to its end, so the run
 * hung silently until `</dev/null` was added. Like Claude Code's «no stdin data
 * received in 3s», eri waits a few seconds for the FIRST byte (or the end) and,
 * if nothing comes, goes on without stdin and says so. Once data starts, Pi reads
 * it to the end as before (`make 2>&1 | eri -p "explain"` is unchanged).
 */

/** Pi's options that take a value: their value is not a prompt. */
const VALUE_FLAGS = new Set([
  "--mode", "--provider", "--model", "--api-key", "--system-prompt", "--append-system-prompt", "--name", "-n", "--session", "--session-id", "--fork",
  "--session-dir", "--models", "--tools", "-t", "--exclude-tools", "-xt", "--thinking", "--export", "--extension", "-e", "--skill", "--prompt-template", "--theme",
]);

/** `-p`/`--print` with a prompt (or an @file) given as an argument: then stdin is only an addition. */
export function printWithPromptArg(piArgs: readonly string[]): boolean {
  let print = false;
  let positional = false;
  for (let i = 0; i < piArgs.length; i++) {
    const a = piArgs[i];
    if (a === "--") {
      positional ||= i + 1 < piArgs.length;
      break;
    }
    if (a === "-p" || a === "--print") print = true;
    else if (VALUE_FLAGS.has(a)) i++;
    else if (!a.startsWith("-")) positional = true;
  }
  return print && positional;
}

/**
 * Waits up to `ms` for the first byte or the end of `stdin`: "data" (the first
 * chunk is put back, Pi reads everything as before), "end" (empty input) or
 * "idle" (silence). For the last two Pi is told stdin is absent: it skips
 * reading a terminal, and an `end` already consumed here would never come again.
 */
export function settleIdleStdin(stdin: NodeJS.ReadStream, ms: number): Promise<"data" | "end" | "idle"> {
  return new Promise((resolve) => {
    const absent = () => Object.defineProperty(stdin, "isTTY", { value: true, configurable: true });
    const done = (how: "data" | "end" | "idle") => {
      clearTimeout(timer);
      stdin.off("data", onData);
      stdin.off("end", onEnd);
      resolve(how);
    };
    const onData = (chunk: Buffer | string) => {
      stdin.pause();
      stdin.unshift(chunk);
      done("data");
    };
    const onEnd = () => {
      absent();
      done("end");
    };
    const timer = setTimeout(() => {
      stdin.pause();
      absent();
      done("idle");
    }, ms);
    stdin.on("data", onData);
    stdin.once("end", onEnd);
  });
}
