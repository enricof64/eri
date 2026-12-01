// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pi's own `--help`, in eri's words (SPEC §481). Pi prints it itself (it calls itself `eri` once
 * identity.ts has run); eri only drops what repeats or contradicts its own help above it.
 */

/** Drops Pi's title (eri printed its own) and the `update` command (eri's own `eri update` wins). */
export function engineHelp(text: string): string {
  return text
    .split("\n")
    .filter((line) => !/AI coding assistant with read, bash, edit, write tools/.test(line) && !/^\s*(\x1b\[[0-9;]*m)*\s*eri update \[source\|self\|pi\]/.test(line))
    .join("\n");
}

/** Runs `fn` with stdout passed through `engineHelp`. */
export async function withEngineHelp<T>(fn: () => Promise<T>, out: NodeJS.WriteStream = process.stdout): Promise<T> {
  const original = out.write.bind(out);
  out.write = ((chunk: unknown, ...rest: unknown[]) => (typeof chunk === "string" ? original(engineHelp(chunk), ...(rest as [])) : original(chunk as never, ...(rest as [])))) as typeof out.write;
  try {
    return await fn();
  } finally {
    out.write = original;
  }
}
